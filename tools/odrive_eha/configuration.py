
import concurrent.futures
import json
import math
import os
import struct
import tempfile
from .pyfibre import fibre
import odrive_eha as odrive
from .utils import OperationAbortedException, yes_no_prompt

def _members(obj):
    """Enumerate the object tree without invoking Fibre's magic property readers."""
    names = set(dir(obj))
    for name in sorted(key for key in names if not key.startswith('_')):
        property_name = '_' + name + '_property'
        if property_name in names:
            yield name, getattr(obj, property_name), True
        else:
            value = getattr(obj, name)
            if isinstance(value, fibre.libfibre.RemoteObject):
                yield name, value, False


def obj_to_path(root, obj):
    for name, member, is_property in _members(root):
        if member is obj:
            return '_' + name + '_property' if is_property else name
        if not is_property:
            subpath = obj_to_path(member, obj)
            if subpath is not None:
                return name + '.' + subpath
    return None


def get_dict(root, obj, is_config_object):
    result = {}
    for name, member, is_property in _members(obj):
        if is_property:
            if is_config_object and hasattr(member, 'exchange'):
                value = member.read()
                if isinstance(value, fibre.libfibre.RemoteObject):
                    value = obj_to_path(root, value)
                    if value is None:
                        raise ValueError("Cannot identify endpoint for " + name)
                result[name] = value
        else:
            sub_dict = get_dict(root, member, name == 'config' or is_config_object)
            if sub_dict:
                result[name] = sub_dict
    return result


# The complete CAN configuration written by the 0.5.6 backup tool. A partial
# user-supplied update must leave omitted fields at their current values.
_LEGACY_CAN_FIELDS = {
    'node_id', 'is_extended', 'heartbeat_rate_ms', 'encoder_rate_ms',
    'motor_error_rate_ms', 'encoder_error_rate_ms', 'controller_error_rate_ms',
    'sensorless_error_rate_ms', 'encoder_count_rate_ms', 'iq_rate_ms',
    'sensorless_rate_ms', 'bus_vi_rate_ms',
}


def _complete_old_board_config(obj, data):
    if not isinstance(data, dict):
        return False
    for name, member, is_property in _members(obj):
        if is_property:
            if name != 'enable_axis1_encoder' and hasattr(member, 'exchange') and name not in data:
                return False
        elif not _complete_old_board_config(member, data.get(name)):
            return False
    return True


def _restore_fields(obj, data, path=()):
    if not isinstance(data, dict):
        raise ValueError("Expected a configuration object at " + '.'.join(path))
    if (len(path) == 3 and path[0] in ('axis0', 'axis1') and path[1:] == ('config', 'can')
            and _LEGACY_CAN_FIELDS.issubset(data) and 'strict_watchdog' not in data
            and hasattr(obj, '_strict_watchdog_property')):
        data = dict(data, strict_watchdog=False)
    if (path == ('config',) and 'enable_axis1_encoder' not in data
            and hasattr(obj, '_enable_axis1_encoder_property') and _complete_old_board_config(obj, data)):
        data = dict(data, enable_axis1_encoder=False)

    for key, value in data.items():
        field_path = path + (key,)
        name = '.'.join(field_path)
        if not key.isidentifier() or key.startswith('_'):
            raise ValueError("Invalid configuration field " + name)
        if isinstance(value, dict):
            child = getattr(obj, key, None)
            if not isinstance(child, fibre.libfibre.RemoteObject):
                raise ValueError("Missing configuration object " + name)
            yield from _restore_fields(child, value, field_path)
        else:
            prop = getattr(obj, '_' + key + '_property', None)
            if prop is None or 'config' not in path:
                raise ValueError("Missing configuration field " + name)
            # Old backups also contain read-only diagnostics within config.
            if hasattr(prop, 'exchange'):
                yield field_path, prop, value


def _resolve_value(root, field, value):
    # Fibre serializes endpoint references as paths, e.g.
    # axis0.controller._input_pos_property. Other backup values are scalars.
    if isinstance(value, (list, tuple)):
        name = '.'.join(field)
        if (len(field) != 3 or field[0] != 'config' or field[2] != 'endpoint'
                or not field[1].startswith('gpio')
                or not field[1].endswith(('_pwm_mapping', '_analog_mapping'))):
            raise ValueError("Expected a scalar configuration value for " + name)
        # Older Fibre exported (endpoint ID, interface CRC). Only the null
        # reference has a meaning independent of the firmware's interface.
        if len(value) == 2 and all(type(part) is int and part == 0 for part in value):
            return None
        raise ValueError("Cannot migrate raw endpoint {!r} for {}. Replace it with the target "
                         "Fibre property path, e.g. axis0.controller._input_pos_property.".format(value, name))
    if not isinstance(value, str):
        return value
    obj = root
    parts = value.split('.')
    for segment in parts[:-1]:
        if not segment.isidentifier() or segment.startswith('_'):
            raise ValueError("Invalid endpoint " + value)
        obj = getattr(obj, segment)
    name = parts[-1]
    if name.startswith('_') and name.endswith('_property'):
        name = name[1:-9]
    if not name.isidentifier() or name.startswith('_'):
        raise ValueError("Invalid endpoint " + value)
    prop = getattr(obj, '_' + name + '_property', None)
    if prop is not None:
        return prop
    target = getattr(obj, name, None)
    if isinstance(target, fibre.libfibre.RemoteObject):
        return target
    raise ValueError("Unknown endpoint " + value)


def _matches(actual, expected):
    if isinstance(actual, float) and isinstance(expected, (int, float)):
        # All firmware floating point properties are transmitted as float32.
        expected = struct.unpack('<f', struct.pack('<f', expected))[0]
        return actual == expected or (math.isnan(actual) and math.isnan(expected))
    return actual == expected


def _verify_fields(device, fields):
    mismatches = []
    for field, _, value in fields:
        obj = device
        name = '.'.join(field)
        try:
            for part in field[:-1]:
                obj = getattr(obj, part)
            actual = getattr(obj, '_' + field[-1] + '_property').read()
            if isinstance(actual, (list, tuple)):
                actual = _resolve_value(device, field, actual)
            expected = _resolve_value(device, field, value)
            if not _matches(actual, expected):
                actual = obj_to_path(device, actual) if isinstance(actual, fibre.libfibre.RemoteObject) else actual
                mismatches.append("{} (expected {!r}, read {!r})".format(name, value, actual))
        except Exception as ex:
            raise RuntimeError("Could not read back " + name) from ex
    if mismatches:
        raise RuntimeError("Configuration readback mismatch: " + ', '.join(mismatches))


def get_temp_config_filename(device):
    serial_number = odrive.get_serial_number_str_sync(device)
    safe_serial_number = ''.join(filter(str.isalnum, serial_number))
    return os.path.join(tempfile.gettempdir(), 'odrive-eha-config-{}.json'.format(safe_serial_number))

def backup_config(device, filename, logger):
    """
    Exports the configuration of an ODrive to a JSON file.
    If no file name is provided, the file is placed into a
    temporary directory.
    """

    if filename is None:
        filename = get_temp_config_filename(device)

    logger.info("Saving configuration to {}...".format(filename))

    if os.path.exists(filename):
        if not yes_no_prompt("The file {} already exists. Do you want to override it?".format(filename), True):
            raise OperationAbortedException()

    data = get_dict(device, device, False)
    if not data:
        raise ValueError("Device returned no writable configuration fields")
    # Keep any previous backup intact if serialization or storage fails.
    temp_file = tempfile.NamedTemporaryFile(mode='w', dir=os.path.dirname(os.path.abspath(filename)),
                                            delete=False)
    try:
        with temp_file:
            json.dump(data, temp_file)
            temp_file.flush()
            os.fsync(temp_file.fileno())
        os.replace(temp_file.name, filename)
    finally:
        if os.path.exists(temp_file.name):
            os.remove(temp_file.name)
    logger.info("Configuration saved.")

def restore_config(device, filename, logger, path=odrive.default_search_path, cancellation_token=None):
    """Apply a JSON backup, reboot and verify its writable fields on the same device."""
    if filename is None:
        filename = get_temp_config_filename(device)
    with open(filename) as file:
        data = json.load(file)

    serial = odrive.get_serial_number_str_sync(device)
    if not serial or any(c not in '0123456789ABCDEF' for c in serial):
        raise ValueError("Cannot identify device for configuration readback")
    logger.info("Restoring configuration from {}...".format(filename))

    # Resolve the complete backup before writing. Calibration flag setters depend
    # on encoder mode, motor type and calibration parameters already being set.
    fields = sorted(_restore_fields(device, data), key=lambda f: f[0][-1] == 'pre_calibrated')
    if not fields:
        raise ValueError("Backup contains no writable configuration fields")
    writes = [(field, prop, _resolve_value(device, field, value)) for field, prop, value in fields]
    for field, prop, value in writes:
        try:
            prop.exchange(value)
        except Exception as ex:
            raise RuntimeError("Could not restore " + '.'.join(field)) from ex

    _verify_fields(device, fields)
    lost = device._on_lost
    try:
        saved = device.save_configuration()
    except fibre.libfibre.ObjectLostError:
        pass  # Current firmware resets before it can reply.
    else:
        if saved is False:
            raise RuntimeError("Device rejected configuration save")
        # Some earlier firmware returns normally and needs an explicit reboot.
        try:
            lost.result(timeout=1)
        except concurrent.futures.TimeoutError:
            try:
                device.reboot()
            except fibre.libfibre.ObjectLostError:
                pass

    fresh = odrive.find_any(path=path, serial_number=serial, timeout=30,
                            cancellation_token=cancellation_token, exclude_device=device)
    if fresh is None or odrive.get_serial_number_str_sync(fresh) != serial:
        raise RuntimeError("Could not reconnect to {} for configuration readback".format(serial))
    stats = getattr(fresh, 'system_stats', None)
    if getattr(stats, 'software_reset_reason', None) == 6:  # SAVE_FAILED
        raise RuntimeError("Device reported configuration save failure after reboot")
    if 'user_config_loaded' in dir(fresh) and not fresh.user_config_loaded:
        raise RuntimeError("Device did not load a saved configuration after reboot")

    _verify_fields(fresh, fields)
    logger.info("Configuration restored and verified on {}.".format(serial))
