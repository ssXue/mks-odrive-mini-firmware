"""Update the MKS ODrive MINI from a local Intel HEX file."""

import io
import os
import platform
import struct
import threading
import time
from pathlib import Path

import libusb_package
import usb.core
from intelhex import IntelHex, IntelHexError

import odrive_eha as odrive
from . import configuration
from .pyfibre import fibre
from .stm32_dfu import DfuDevice
from .utils import Event, OperationAbortedException, yes_no_prompt

# Firmware/Board/v3/STM32F405RGTx_FLASH.ld reserves the last 256 KiB for NVM.
_FLASH = 0x08000000
_NVM = 0x080C0000


def load_firmware(filename):
    """Read the complete local file before USB discovery."""
    if filename is None:
        raise ValueError("A local MINI firmware HEX file is required")
    path = Path(filename)
    if not path.is_file():
        raise ValueError(f"Local firmware file not found: {path}")
    text = path.read_text(encoding="ascii")
    # IntelHex accepts unterminated input and stops at the first EOF.
    records = [line for line in text.upper().splitlines() if line]
    if not records or records[-1] != ":00000001FF" or ":00000001FF" in records[:-1]:
        raise ValueError("Expected a single final Intel HEX end-of-file record")
    try:
        image = IntelHex(io.StringIO(text))
    except IntelHexError as error:
        raise ValueError(f"Invalid Intel HEX: {error}") from error
    segments = image.segments()
    if not segments or segments[0][0] != _FLASH or segments[0][1] < _FLASH + 8 or segments[-1][1] > _NVM:
        raise ValueError("Expected a MINI application at 0x08000000 within the 768 KiB flash area")
    sp, entry = struct.unpack("<II", image.tobinstr(start=_FLASH, size=8))
    if not (0x20000000 < sp <= 0x20020000 and sp % 4 == 0 and entry & 1 and
            any(start <= (entry & ~1) < end for start, end in segments)):
        raise ValueError("Invalid MINI stack or reset vector")
    return image


def get_fw_version_string(fw_version):
    if (fw_version[0], fw_version[1], fw_version[2]) == (0, 0, 0):
        return "[unknown version]"
    else:
        return "v{}.{}.{}{}".format(fw_version[0], fw_version[1], fw_version[2], "-dev" if fw_version[3] else "")

def get_hw_version_string(hw_version):
    if hw_version == (0, 0, 0):
        return "[unknown version]"
    else:
        return "v{}.{}{}".format(hw_version[0], hw_version[1], ("-" + str(hw_version[2]) + "V") if hw_version[2] > 0 else "")

def populate_sectors(sectors, hexfile):
    """
    Checks for which on-device sectors there is data in the hex file and
    returns a (sector, data) tuple for each touched sector where data
    is a byte array of the same size as the sector.
    """
    segments = hexfile.segments()
    for sector in sectors:
        addr = sector['addr']
        size = sector['len']
        if any(start < addr + size and end > addr for start, end in segments):
            yield (sector, hexfile.tobinarray(addr, addr + size - 1))


def get_first_mismatch_index(array1, array2):
    """
    Compares two arrays and returns the index of the
    first unequal item or None if both arrays are equal
    """
    if len(array1) != len(array2):
        raise Exception("arrays must be same size")
    for pos in range(len(array1)):
        if (array1[pos] != array2[pos]):
            return pos
    return None

def dump_otp(dfudev):
    """
    Dumps the contents of the one-time-programmable
    memory for debugging purposes.
    The OTP is used to determine the board version.
    """
    # 512 Byte OTP
    otp_sector = [s for s in dfudev.sectors if s['name'] == 'OTP Memory' and s['addr'] == 0x1fff7800][0]
    data = dfudev.read_sector(otp_sector)
    print(' '.join('{:02X}'.format(x) for x in data))

    # 16 lock bytes
    otp_lock_sector = [s for s in dfudev.sectors if s['name'] == 'OTP Memory' and s['addr'] == 0x1fff7A00][0]
    data = dfudev.read_sector(otp_lock_sector)
    print(' '.join('{:02X}'.format(x) for x in data))

def show_deferred_message(message, cancellation_token):
    """
    Shows a message after 10s, unless cancellation_token gets set.
    """
    def show_message_thread(message, cancellation_token):
        for _ in range(1,10):
            if cancellation_token.is_set():
                return
            time.sleep(1)
        if not cancellation_token.is_set():
            print(message)
    t = threading.Thread(target=show_message_thread, args=(message, cancellation_token))
    t.daemon = True
    t.start()

def put_into_dfu_mode(device, cancellation_token):
    """
    Puts the specified device into DFU mode
    """
    if not hasattr(device, "enter_dfu_mode"):
        print("The firmware on device {:08X} cannot soft enter DFU mode.\n"
              "Please remove power, put the DFU switch into DFU mode,\n"
              "then apply power again. Then try again.\n"
              "If it still doesn't work, you can try to use the DeFuse app or \n"
              "dfu-util, see the odrive documentation.\n"
              "You can also flash the firmware using STLink (`make flash`)"
              .format(device.serial_number))
        raise OperationAbortedException()

    print("Putting device {:08X} into DFU mode...".format(device.serial_number))
    try:
        device.enter_dfu_mode()
    except fibre.ObjectLostError:
        pass # this is expected because the device reboots
    if platform.system() == "Windows":
        show_deferred_message("Still waiting for the device to reappear.\n"
                            "Use the Zadig utility to set the driver of 'STM32 BOOTLOADER' to libusb-win32.",
                            cancellation_token)

def find_device_in_dfu_mode(serial_number, cancellation_token):
    """
    Polls libusb until a device in DFU mode is found
    """
    while not cancellation_token.is_set():
        stm_devices = libusb_package.find(idVendor=0x0483, idProduct=0xdf11, find_all=True)
        for dev in stm_devices:
            try:
                if (serial_number is None) or (dev.serial_number == serial_number):
                    return dev
            except ValueError:
                print("found device but could not check serial number (retrying in 1s)")
        time.sleep(1)
    raise OperationAbortedException()

def get_hw_version_in_dfu_mode(dfudev):
    """
    Reads the hardware version from one-time-programmable memory.
    This is written on all ODrives sold since Summer 2018.
    """
    otp_sector = next((s for s in dfudev.sectors
                       if s['name'] == 'OTP Memory' and s['addr'] == 0x1fff7800), None)
    if otp_sector is None:
        raise RuntimeError("No STM32 OTP region for hardware identification")
    otp_data = dfudev.read_sector(otp_sector)
    if otp_data[0] == 0:
        otp_data = otp_data[16:]
    if otp_data[0] == 0xfe:
        return (otp_data[3], otp_data[4], otp_data[5])
    else:
        return None

def unlock_device(serial_number, cancellation_token):
    print("Looking for ODrive in DFU mode...")
    print("If the program hangs at this point, try to set the DFU switch to \"DFU\" and power cycle the ODrive.")

    stm_device = find_device_in_dfu_mode(serial_number, cancellation_token)
    dfudev = DfuDevice(stm_device)

    print("Unlocking device (this may take a few seconds)...")
    dfudev.unprotect()
    print("Read-unprotect requested. Wait for the board to finish erasing.")
    print("")
    print("Now do the following:")
    print(" 1. Put the DFU switch on the ODrive to \"DFU\"")
    print(" 2. Power-cycle the ODrive")
    print(" 3. Run \"odrivetool-eha dfu <file.hex>\" (or any third party DFU tool)")
    print(" 4. Put the DFU switch on the ODrive to \"RUN\"")


def update_device(device, firmware, logger, cancellation_token):
    """Update a device from a local MINI image."""
    image = load_firmware(firmware)
    _update_device(device, image, logger, cancellation_token)


def _update_device(device, hexfile, logger, cancellation_token):
    if isinstance(device, usb.core.Device):
        found_in_dfu = True
        serial_number = device.serial_number
        dfudev = DfuDevice(device)
        if logger._verbose:
            logger.debug("OTP:")
            dump_otp(dfudev)
        hw_version = get_hw_version_in_dfu_mode(dfudev) or (0, 0, 0)

    else:
        found_in_dfu = False
        serial_number = "{:08X}".format(device.serial_number)
        dfudev = None

        # Read hardware version as reported from firmware
        hw_version_major = device.hw_version_major if hasattr(device, 'hw_version_major') else 0
        hw_version_minor = device.hw_version_minor if hasattr(device, 'hw_version_minor') else 0
        hw_version_variant = device.hw_version_variant if hasattr(device, 'hw_version_variant') else 0
        hw_version = (hw_version_major, hw_version_minor, hw_version_variant)

    if hw_version < (3, 5, 0):
        print("  DFU mode is not supported on board version 3.4 or earlier.")
        print("  This is because entering DFU mode on such a device would")
        print("  break the brake resistor FETs under some circumstances.")
        print("Warning: DFU mode is not supported on ODrives earlier than v3.5 unless you perform a hardware mod.")
        if not yes_no_prompt("Do you still want to continue?", False):
            raise OperationAbortedException()

    fw_version_major = device.fw_version_major if hasattr(device, 'fw_version_major') else 0
    fw_version_minor = device.fw_version_minor if hasattr(device, 'fw_version_minor') else 0
    fw_version_revision = device.fw_version_revision if hasattr(device, 'fw_version_revision') else 0
    fw_version_prerelease = device.fw_version_unreleased != 0 if hasattr(device, 'fw_version_unreleased') else True
    fw_version = (fw_version_major, fw_version_minor, fw_version_revision, fw_version_prerelease)

    print("Found ODrive {} ({}) with firmware {}{}".format(
                serial_number,
                get_hw_version_string(hw_version),
                get_fw_version_string(fw_version),
                " in DFU mode" if dfudev is not None else ""))

    if not yes_no_prompt("The local HEX has no board or version metadata. "
                         "Flash this image to {}?".format(serial_number), False):
        raise OperationAbortedException()

    logger.debug("Contiguous segments in hex file:")
    for start, end in hexfile.segments():
        logger.debug(" {:08X} to {:08X}".format(start, end - 1))

    # Back up configuration
    backup_filename = None
    if dfudev is None:
        if getattr(device, 'user_config_loaded', False):
            backup_filename = configuration.get_temp_config_filename(device)
            configuration.backup_config(device, backup_filename, logger)
    elif not yes_no_prompt("The configuration cannot be backed up because the device is already in DFU mode. The configuration may be lost after updating. Do you want to continue anyway?", True):
        raise OperationAbortedException()

    # Put the device into DFU mode if it's not already in DFU mode
    if dfudev is None:
        find_odrive_cancellation_token = Event(cancellation_token)
        put_into_dfu_mode(device, find_odrive_cancellation_token)
        stm_device = find_device_in_dfu_mode(serial_number, cancellation_token)
        find_odrive_cancellation_token.set()
        dfudev = DfuDevice(stm_device)

    hw_version = get_hw_version_in_dfu_mode(dfudev)
    if hw_version is None:
        logger.error("Could not determine hardware version. Flashing precompiled "
                     "firmware could lead to unexpected results. Please use an "
                     "STLink/2 to force-update the firmware anyway. Refer to "
                     "https://docs.odriverobotics.com/developer-guide for details.")
        # Jump to application
        dfudev.jump_to_application(_FLASH)
        raise OperationAbortedException()

    logger.debug("Sectors on device: ")
    for sector in dfudev.sectors:
        logger.debug(" {:08X} to {:08X} ({})".format(
            sector['addr'],
            sector['addr'] + sector['len'] - 1,
            sector['name']))

    # fill sectors with data
    internal_flash_sectors = [s for s in dfudev.sectors if s["name"] == "Internal Flash"]
    touched_sectors = list(populate_sectors(internal_flash_sectors, hexfile))
    if not touched_sectors or any(s["mode"] != "g" for s in internal_flash_sectors):
        raise RuntimeError("No usable STM32 internal flash for this image")
    for start, end in hexfile.segments():
        covered = sum(max(0, min(end, s["addr"] + s["len"]) - max(start, s["addr"]))
                      for s, _ in touched_sectors)
        if covered != end - start:
            raise RuntimeError("Image extends beyond the device's internal flash")

    logger.debug("The following sectors will be flashed: ")
    for sector,_ in touched_sectors:
        logger.debug(" {:08X} to {:08X}".format(sector['addr'], sector['addr'] + sector['len'] - 1))

    # Erase
    try:
        for i, sector in enumerate(internal_flash_sectors, 1):
            print("Erasing... (sector {}/{})  \r".format(i, len(internal_flash_sectors)), end='', flush=True)
            dfudev.erase_sector(sector)
        print('Erasing... done            \r', end='', flush=True)
    finally:
        print('', flush=True)

    # Flash
    try:
        for i, (sector, data) in enumerate(touched_sectors):
            print("Flashing... (sector {}/{})  \r".format(i, len(touched_sectors)), end='', flush=True)
            dfudev.write_sector(sector, data)
        print('Flashing... done            \r', end='', flush=True)
    finally:
        print('', flush=True)

    # Verify
    try:
        for i, (sector, expected_data) in enumerate(touched_sectors):
            print("Verifying... (sector {}/{})  \r".format(i, len(touched_sectors)), end='', flush=True)
            observed_data = dfudev.read_sector(sector)
            mismatch_pos = get_first_mismatch_index(observed_data, expected_data)
            if not mismatch_pos is None:
                mismatch_pos -= mismatch_pos % 16
                observed_snippet = ' '.join('{:02X}'.format(x) for x in observed_data[mismatch_pos:mismatch_pos+16])
                expected_snippet = ' '.join('{:02X}'.format(x) for x in expected_data[mismatch_pos:mismatch_pos+16])
                raise RuntimeError("Verification failed around address 0x{:08X}:\n".format(sector['addr'] + mismatch_pos) +
                                   "  expected: " + expected_snippet + "\n"
                                   "  observed: " + observed_snippet)
        print('Verifying... done            \r', end='', flush=True)
    finally:
        print('', flush=True)


    # Restart only after every byte verifies.
    dfudev.jump_to_application(_FLASH)

    if not found_in_dfu:
        logger.info("Waiting for the device to reappear...")
        device = odrive.find_any(odrive.default_usb_search_path, serial_number,
                                 cancellation_token, timeout=30, exclude_device=device)

        if device is None:
            if backup_filename is not None:
                logger.warn("Configuration backup retained at {}".format(backup_filename))
            raise RuntimeError("Device {} did not reappear after DFU".format(serial_number))
        if backup_filename is not None:
            try:
                configuration.restore_config(device, backup_filename, logger,
                                             path=odrive.default_usb_search_path,
                                             cancellation_token=cancellation_token)
            except Exception:
                logger.warn("Configuration backup retained at {}".format(backup_filename))
                raise
            os.remove(backup_filename)
        
        logger.success("Device firmware update successful.")
    else:
        logger.success("Firmware upload successful.")
        logger.info("To complete the firmware update, set the DFU switch to \"RUN\" and power cycle the board.")
    

def launch_dfu(args, logger, cancellation_token):
    image = load_firmware(args.file)
    logger.info("Waiting for ODrive...")
    # Poll both modes in one thread so PyUSB scan failures reach the caller.
    while not cancellation_token.is_set():
        for device in libusb_package.find(idVendor=0x0483, idProduct=0xdf11, find_all=True):
            if args.serial_number is None or device.serial_number == args.serial_number:
                return _update_device(device, image, logger, cancellation_token)
        device = odrive.find_any(odrive.default_usb_search_path, args.serial_number,
                                 cancellation_token, timeout=1)
        if device is not None:
            return _update_device(device, image, logger, cancellation_token)
    raise OperationAbortedException()
