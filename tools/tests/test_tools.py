"""Exercise the public CLI and DFU transport without accessing USB or system files."""

import contextlib
import io
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import usb.core
from intelhex import IntelHex

import odrive_eha
from odrive_eha import cli, configuration, dfu
from odrive_eha.pyfibre.fibre import Event
from odrive_eha.stm32_dfu import DfuDevice


class ToolsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.image = self.root / "mini.hex"

    def cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return cli.main(args)

    def write_hex(self, offset=0x08000000, entry=0x08000009):
        image = IntelHex()
        image.puts(offset, struct.pack("<IIH", 0x20020000, entry, 0x4770))
        image.write_hex_file(str(self.image))
        return image

    def test_dfu_refuses_missing_or_invalid_files_before_discovery(self):
        with patch.object(dfu.libusb_package, "find") as scan, patch.object(odrive_eha, "find_any") as find:
            with self.assertRaises(SystemExit) as missing:
                self.cli("dfu")
            self.assertEqual(missing.exception.code, 2)
            with self.assertRaises(ValueError):
                dfu.update_device(None, None, None, None)
            self.assertEqual(self.cli("dfu", str(self.image)), 1)
            for content in ("", ":00000001FF\n", ":bad\n:00000001FF\n"):
                self.image.write_text(content)
                self.assertEqual(self.cli("dfu", str(self.image)), 1)
            self.write_hex(offset=0x080C0000)
            self.assertEqual(self.cli("dfu", str(self.image)), 1)
            self.write_hex(entry=0x08000008)
            self.assertEqual(self.cli("dfu", str(self.image)), 1)
            image = self.write_hex()
            self.image.write_text(self.image.read_text().split(":00000001FF")[0])
            self.assertEqual(self.cli("dfu", str(self.image)), 1)
            image[0x1FFF7800] = 1
            image.write_hex_file(str(self.image))
            self.assertEqual(self.cli("dfu", str(self.image)), 1)
            scan.assert_not_called()
            find.assert_not_called()

    def test_discovery_does_not_silently_ignore_path_for_dfu(self):
        self.write_hex()
        with patch.object(dfu.libusb_package, "find") as scan:
            self.assertEqual(self.cli("--path", "usb:1:2", "dfu", str(self.image)), 1)
            scan.assert_not_called()

    def test_refusal_does_not_reboot_or_report_success(self):
        self.write_hex()
        board = Mock(serial_number=1234, hw_version_major=3, hw_version_minor=6, hw_version_variant=56,
                     fw_version_major=0, fw_version_minor=5, fw_version_revision=8, fw_version_unreleased=0)
        with patch.object(dfu.libusb_package, "find", return_value=[]), \
             patch.object(odrive_eha, "find_any", return_value=board), \
             patch.object(dfu, "yes_no_prompt", return_value=False):
            self.assertEqual(self.cli("dfu", str(self.image)), 1)
            board.enter_dfu_mode.assert_not_called()

    def test_default_backup_does_not_shadow_legacy_backup(self):
        board = Mock()
        board._serial_number_property.read.return_value = 0x1ABC
        with patch.object(tempfile, "gettempdir", return_value=str(self.root)):
            legacy = self.root / "odrive-config-1ABC.json"
            legacy.write_text("{}")
            name = configuration.get_temp_config_filename(board)
            self.assertEqual(Path(name), self.root / "odrive-eha-config-1ABC.json")
            with self.assertRaises(FileNotFoundError):
                configuration.restore_config(board, None, Mock())
            self.assertEqual(legacy.read_text(), "{}")

    def test_udev_uses_existing_rules_and_preserves_custom_content(self):
        rules = self.root / "91-odrive.rules"
        with patch.object(cli.platform, "system", return_value="Linux"), \
             patch.object(cli, "Path", return_value=rules), patch.object(subprocess, "run") as run:
            self.assertEqual(self.cli("udev-setup"), 0)
            self.assertIn('ATTR{idProduct}=="df11"', rules.read_text())
            self.assertEqual(self.cli("udev-setup"), 0)
            self.assertEqual(run.call_count, 4)
            rules.write_text("# custom")
            self.assertEqual(self.cli("udev-setup"), 1)
            self.assertEqual(rules.read_text(), "# custom")
            self.assertEqual(run.call_count, 4)

    def test_usb_round_trip(self):
        image = self.write_hex()
        image[0x0800080A] = 77  # second DFU block
        image.write_hex_file(str(self.image))
        board = Bootloader()
        with patch.object(dfu.libusb_package, "find", return_value=[Mock(serial_number="OTHER"), board.usb]), \
             patch.object(usb.util, "get_string", side_effect=board.describe), \
             patch.object(dfu, "yes_no_prompt", return_value=True):
            self.assertEqual(self.cli("--serial-number", "AABB", "dfu", str(self.image)), 0)
        self.assertEqual(board.erased, [0x08000000])
        self.assertEqual(board.flash, image.tobinstr(start=0x08000000, size=4096))
        self.assertEqual(board.read_blocks, [2, 3])
        self.assertEqual(board.jumped, 0x08000000)

    def test_verification_mismatch_never_jumps(self):
        self.write_hex()
        board = Bootloader()
        board.corrupt = True
        with patch.object(usb.util, "get_string", side_effect=board.describe), \
             patch.object(dfu, "yes_no_prompt", return_value=True), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "Verification failed"):
                dfu.update_device(board.usb, self.image, Mock(), Event())
        self.assertIsNone(board.jumped)

    def test_short_transfer_and_device_errors_abort_without_repeating_erase(self):
        for sequence, error in (([b"\x02", 1], "Short DFU control write"),
                                ([b"\x02", 5, b""], "Short DFU control read"),
                                ([b"\x02", 5, bytes([4, 0, 0, 0, 10, 0])], "status 4")):
            board = Bootloader()
            with patch.object(usb.util, "get_string", side_effect=board.describe):
                dev = DfuDevice(board.usb)
            board.usb.ctrl_transfer.side_effect = sequence
            with self.assertRaisesRegex(RuntimeError, error):
                dev.erase_sector(dev.sectors[0])
            writes = [c for c in board.usb.ctrl_transfer.call_args_list if c.args[0] == 0x21]
            self.assertEqual(len(writes), 1)


class Bootloader:
    """USB control endpoint with separate OTP and internal flash address spaces."""

    def __init__(self):
        self.usb = MagicMock(spec=usb.core.Device)
        self.usb.serial_number = "AABB"
        self.usb[0].__iter__.return_value = [Mock(iInterface=i, bInterfaceNumber=0) for i in (1, 2)]
        self.usb.ctrl_transfer.side_effect = self.transfer
        self.flash = bytearray(4096)
        self.erased = []
        self.read_blocks = []
        self.jumped = None
        self.corrupt = False
        self.address = 0
        self.state = 2

    def describe(self, device, index):
        return {1: "@Internal Flash /0x08000000/01*004Kg",
                2: "@OTP Memory /0x1FFF7800/01*512 e,01*016 e"}[index]

    def transfer(self, direction, request, block, interface, payload):
        assert interface == 0
        if direction == 0xA1:
            if request == 5:
                return bytes([self.state])
            if request == 3:
                state = self.state
                if state == 4:
                    self.state = 5
                return bytes([0, 0, 0, 0, state, 0])
            assert request == 2 and block >= 2
            self.state = 9
            if self.address == 0x1FFF7800:
                return bytes([254, 0, 0, 3, 6, 56]).ljust(payload, b"\0")
            self.read_blocks.append(block)
            offset = (block - 2) * 2048
            result = self.flash[offset:offset + payload]
            if self.corrupt:
                result[0] ^= 1
            return result
        assert direction == 0x21
        if request == 6:
            self.state = 2
            return 0
        assert request == 1
        self.state = 4
        if not payload:
            self.jumped = self.address
            self.state = 7
        elif block == 0:
            command, address = struct.unpack("<BI", payload)
            if command == 0x41:
                self.erased.append(address)
                self.flash[:] = b"\xff" * len(self.flash)
            else:
                assert command == 0x21
                self.address = address
        else:
            assert self.address == 0x08000000 and block >= 2
            offset = (block - 2) * 2048
            self.flash[offset:offset + len(payload)] = payload
        return len(payload)
