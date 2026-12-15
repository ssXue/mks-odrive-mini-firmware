"""Host-only regression tests. Run with PYTHONPATH=tools python3 -m unittest discover
-s tools/odrive_eha/tests -p test_config_restore.py.
"""
import contextlib
import concurrent.futures
import io
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import odrive_eha as odrive
from odrive_eha import configuration, dfu
from odrive_eha.pyfibre import fibre
from intelhex import IntelHex


class ObjectLostError(Exception):
    pass


class Node:
    def prop(self, name, value, writable=True):
        prop = Node()
        prop.read = Mock(return_value=value)
        if writable:
            prop.exchange = Mock(side_effect=lambda new: setattr(prop.read, 'return_value', new))
        setattr(self, '_' + name + '_property', prop)
        setattr(self, name, value)
        return prop


def device(limit=0.0):
    board = Node()
    board.prop('serial_number', 0x1ABC234567)
    board.user_config_loaded = 1
    board.hw_version_major, board.hw_version_minor, board.hw_version_variant = (3, 6, 56)
    board.config = Node()
    board.config.prop('current_limit', limit)
    board.axis0 = Node()
    board.axis0.config = Node()
    board.axis0.config.can = Node()
    for key in configuration._LEGACY_CAN_FIELDS:
        board.axis0.config.can.prop(key, False if key == 'is_extended' else 0)
    board.axis0.config.can.prop('strict_watchdog', True)
    board.axis0.encoder = Node()
    board.axis0.encoder.config = Node()
    board.axis0.encoder.config.prop('pre_calibrated', False)
    board.axis0.encoder.config.prop('mode', 0)
    board._on_lost = concurrent.futures.Future()
    board.save_configuration = Mock(side_effect=ObjectLostError)
    board.reboot = Mock(side_effect=ObjectLostError)
    return board


class ConfigRestoreTests(unittest.TestCase):
    def setUp(self):
        # Replace just the private backend, never the legacy top-level fibre package.
        native = Mock(ObjectLostError=ObjectLostError, RemoteObject=Node)
        backend = patch.dict(vars(fibre), {"libfibre": native})
        backend.start()
        self.addCleanup(backend.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.filename = Path(temp.name) / 'backup.json'
        self.device = device()
        self.fresh = device()
        self.logger = Mock()

    def restore(self, backup):
        self.filename.write_text(json.dumps(backup))
        with patch.object(odrive, 'find_any', return_value=self.fresh) as discover:
            configuration.restore_config(self.device, self.filename, self.logger, path='custom')
        discover.assert_called_once_with(path='custom', serial_number='1ABC234567',
                                         timeout=30, cancellation_token=None, exclude_device=self.device)

    def test_known_fields_and_precalibration_written_in_dependency_order(self):
        mode = self.device.axis0.encoder.config._mode_property
        pre = self.device.axis0.encoder.config._pre_calibrated_property

        def set_pre(value):
            pre.read.return_value = value and mode.read() == 257

        pre.exchange.side_effect = set_pre
        self.fresh.axis0.encoder.config._mode_property.read.return_value = 257
        self.fresh.axis0.encoder.config._pre_calibrated_property.read.return_value = True
        self.restore({'axis0': {'encoder': {'config': {'pre_calibrated': True, 'mode': 257}}}})
        pre.exchange.assert_called_once_with(True)
        self.fresh.axis0.encoder.config._pre_calibrated_property.read.assert_called_once()

    def test_legacy_can_full_migrates_and_partial_keeps_default(self):
        can = self.fresh.axis0.config.can
        can._node_id_property.read.return_value = 42
        full = {key: False if key == 'is_extended' else 0 for key in configuration._LEGACY_CAN_FIELDS}
        full['node_id'] = 42
        self.restore({'axis0': {'config': {'can': {'node_id': 42}}}})
        self.device.axis0.config.can._strict_watchdog_property.exchange.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, 'strict_watchdog'):
            self.restore({'axis0': {'config': {'can': full}}})
        can._strict_watchdog_property.read.return_value = False
        self.restore({'axis0': {'config': {'can': full}}})

    def test_standalone_encoder_opt_in_from_old_and_new_backups(self):
        for board in (self.device, self.fresh):
            board.config.prop('enable_uart_a', True)
            board.config.prop('enable_axis1_encoder', True)
            board.config.gpio1_pwm_mapping = Node()
            board.config.gpio1_pwm_mapping.prop('min', 0.0)
        opt_in = self.device.config._enable_axis1_encoder_property
        self.restore({'config': {'enable_uart_a': True}})
        old_board_config = {'current_limit': 0.0, 'enable_uart_a': True, 'gpio1_pwm_mapping': {}}
        self.restore({'config': old_board_config})
        opt_in.exchange.assert_not_called()

        old_board_config['gpio1_pwm_mapping']['min'] = 0.0
        self.fresh.config._enable_axis1_encoder_property.read.return_value = False
        self.restore({'config': old_board_config})
        opt_in.exchange.assert_called_once_with(False)

        self.fresh.config._enable_axis1_encoder_property.read.return_value = True
        self.restore({'config': dict(old_board_config, enable_axis1_encoder=True)})
        opt_in.exchange.assert_called_with(True)

    def test_legacy_readonly_fields_and_float32(self):
        self.device.config.prop('diagnostic', 7, writable=False)
        self.fresh.config._current_limit_property.read.return_value = struct.unpack('<f', struct.pack('<f', 0.1))[0]
        self.device.config._current_limit_property.exchange.side_effect = lambda v: setattr(
            self.device.config._current_limit_property.read, 'return_value',
            struct.unpack('<f', struct.pack('<f', v))[0])
        self.restore({'config': {'diagnostic': 3, 'current_limit': 0.1}})
        self.assertTrue(configuration._matches(float('inf'), float('inf')))
        self.assertTrue(configuration._matches(float('nan'), float('nan')))
        self.assertFalse(configuration._matches(0.0, 1e-9))

    def test_readback_rejects_fallback_to_defaults_or_wrong_board(self):
        self.fresh.user_config_loaded = 0
        with self.assertRaisesRegex(RuntimeError, 'did not load'):
            self.restore({'config': {'current_limit': 0}})
        self.fresh._serial_number_property.read.return_value = 77
        with self.assertRaisesRegex(RuntimeError, 'reconnect'):
            self.restore({'config': {'current_limit': 0}})

    def test_missing_field_stops_before_any_write(self):
        with self.assertRaisesRegex(ValueError, 'config.removed'):
            self.restore({'config': {'current_limit': 4, 'removed': 42}})
        self.device.config._current_limit_property.exchange.assert_not_called()
        self.device.save_configuration.assert_not_called()

    def test_rejected_save_or_field_prevents_success(self):
        self.device.save_configuration.side_effect = None
        self.device.save_configuration.return_value = False
        with self.assertRaisesRegex(RuntimeError, 'rejected'):
            self.restore({'config': {'current_limit': 0}})
        self.device.reboot.assert_not_called()
        self.device.config._current_limit_property.exchange.side_effect = ObjectLostError
        with self.assertRaisesRegex(RuntimeError, 'config.current_limit'):
            self.restore({'config': {'current_limit': 7}})
        self.assertEqual(self.device.save_configuration.call_count, 1)

    def test_silently_ignored_setter_does_not_overwrite_flash(self):
        self.device.config._current_limit_property.exchange.side_effect = None
        with self.assertRaisesRegex(RuntimeError, 'expected 6, read 0'):
            self.restore({'config': {'current_limit': 6}})
        self.device.save_configuration.assert_not_called()

    def test_dropped_device_during_readback_fails_with_field(self):
        self.fresh.config._current_limit_property.read.side_effect = ObjectLostError
        with self.assertRaisesRegex(RuntimeError, 'Could not read back config.current_limit'):
            self.restore({'config': {'current_limit': 0}})

    def test_reported_flash_failure_even_when_old_value_matches(self):
        self.fresh.system_stats = Node()
        self.fresh.system_stats.software_reset_reason = 6
        with self.assertRaisesRegex(RuntimeError, 'reported configuration save failure'):
            self.restore({'config': {'current_limit': 0}})

    def test_incomplete_backup_preserves_previous_file(self):
        self.filename.write_text('existing backup')
        with patch.object(configuration, 'yes_no_prompt', return_value=True), patch.object(
                configuration.json, 'dump', side_effect=OSError('disk full')):
            with self.assertRaisesRegex(OSError, 'disk full'):
                configuration.backup_config(self.device, self.filename, self.logger)
        self.assertEqual(self.filename.read_text(), 'existing backup')
        self.assertEqual(list(self.filename.parent.iterdir()), [self.filename])

    def test_reboot_required_when_save_returns_normally(self):
        self.device._on_lost = Mock()
        self.device._on_lost.result.side_effect = concurrent.futures.TimeoutError
        self.device.save_configuration.side_effect = None
        self.device.save_configuration.return_value = True
        self.restore({'config': {'current_limit': 0}})
        self.device.reboot.assert_called_once()
        self.device._on_lost.result.side_effect = None
        self.restore({'config': {'current_limit': 0}})
        self.assertEqual(self.device.reboot.call_count, 1)

    def test_reference_backup_and_restore(self):
        self.device.config.prop('endpoint', self.device.config._current_limit_property)
        self.device.config.prop('diagnostic', 9, writable=False)
        data = configuration.get_dict(self.device, self.device, False)
        self.assertEqual(data['config']['endpoint'], 'config._current_limit_property')
        self.assertNotIn('diagnostic', data['config'])
        self.fresh.config.prop('endpoint', self.fresh.config._current_limit_property)
        self.restore({'config': {'endpoint': data['config']['endpoint']}})
        self.device.config._endpoint_property.exchange.assert_called_once_with(
            self.device.config._current_limit_property)

    def test_legacy_null_endpoint_pairs_round_trip_as_null(self):
        mappings = ['gpio{}_pwm_mapping'.format(i) for i in range(1, 5)] + [
            'gpio3_analog_mapping', 'gpio4_analog_mapping']
        for name in mappings:
            for board in (self.device, self.fresh):
                mapping = Node()
                setattr(board.config, name, mapping)
                mapping.prop('endpoint', None)
        # A legacy reader may also return the null pair on readback.
        self.fresh.config.gpio3_analog_mapping._endpoint_property.read.return_value = (0, 0)
        self.restore({'config': {name: {'endpoint': [0, 0]} for name in mappings}})
        for name in mappings:
            getattr(self.device.config, name)._endpoint_property.exchange.assert_called_once_with(None)

    def test_nonzero_legacy_endpoint_or_array_on_scalar_rejected_before_write(self):
        self.device.config.gpio1_pwm_mapping = Node()
        self.device.config.gpio1_pwm_mapping.prop('endpoint', None)
        with self.assertRaisesRegex(ValueError, r'gpio1_pwm_mapping\.endpoint.*Fibre property path'):
            self.restore({'config': {'current_limit': 4, 'gpio1_pwm_mapping': {'endpoint': [10, 32422]}}})
        self.device.config._current_limit_property.exchange.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'scalar configuration value for config.current_limit'):
            self.restore({'config': {'current_limit': [0, 0]}})
        self.device.save_configuration.assert_not_called()

    def test_discovery_excludes_previous_connection_and_times_out(self):
        serial = '1ABC234567'
        with patch.object(odrive, '_discovery_started', [True]), patch.object(
                odrive, '_discovery_path', ['test']), patch.object(odrive, '_objects', [(self.device, serial)]):
            self.assertIsNone(odrive.find_any('test', serial, timeout=0.001, exclude_device=self.device))
            odrive._objects.append((self.fresh, serial))
            self.assertIs(odrive.find_any('test', serial, timeout=0, exclude_device=self.device), self.fresh)

    def test_dfu_keeps_backup_on_failed_readback(self):
        self.device.config._current_limit_property.read.return_value = 4.0
        firmware = self.filename.with_suffix('.hex')
        image = IntelHex()
        image.puts(0x08000000, struct.pack("<IIH", 0x20020000, 0x08000009, 0x4770))
        image.write_hex_file(str(firmware))
        flash = Mock(sectors=[dict(name="Internal Flash", addr=0x08000000, len=16, mode="g")])
        flash.read_sector.return_value = image.tobinarray(0x08000000, 0x0800000f)
        with contextlib.ExitStack() as stack:
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            stack.enter_context(patch.object(configuration, 'get_temp_config_filename', return_value=self.filename))
            stack.enter_context(patch.object(dfu, 'put_into_dfu_mode'))
            stack.enter_context(patch.object(dfu, 'find_device_in_dfu_mode'))
            stack.enter_context(patch.object(dfu, 'yes_no_prompt', return_value=True))
            stack.enter_context(patch.object(dfu, 'DfuDevice', return_value=flash))
            stack.enter_context(patch.object(dfu, 'get_hw_version_in_dfu_mode', return_value=(3, 6, 56)))
            stack.enter_context(patch.object(odrive, 'find_any', side_effect=[device(), self.fresh]))
            with self.assertRaisesRegex(RuntimeError, 'config.current_limit'):
                dfu.update_device(self.device, firmware, self.logger, None)
        self.assertEqual(json.loads(self.filename.read_text())['config']['current_limit'], 4.0)
        self.logger.success.assert_not_called()


if __name__ == '__main__':
    unittest.main()
