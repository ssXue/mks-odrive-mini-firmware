"""STM32F405 ROM bootloader transport (USB DFU 1.1 and ST AN3156).

The MINI uses internal flash, OTP reads and explicit read-unprotect.
"""

import re
import struct
import time

import usb.util


# USB DFU 1.1 class requests and protocol states.
_DNLOAD, _UPLOAD, _GETSTATUS, _CLRSTATUS, _GETSTATE, _ABORT = range(1, 7)
_IDLE, _SYNC, _BUSY, _DOWNLOADED, _LEAVING, _MANIFEST, _RESET, _UPLOADED, _ERROR = range(2, 11)
_BLOCK_SIZE = 2048


def _regions(description, interface):
    # Example: @Internal Flash /0x08000000/04*016Kg,01*064Kg,07*128Kg
    label, address, layout = description.split("/")
    name = label.removeprefix("@").strip()
    start = int(address, 0)
    for group in layout.split(","):
        match = re.fullmatch(r"(\d+)\*(\d+)([ BKM])([a-g])", group.strip())
        if not match:
            raise ValueError(f"Invalid STM32 memory descriptor: {description}")
        count, size, unit, access = match.groups()
        length = int(size) * {" ": 1, "B": 1, "K": 1024, "M": 1048576}[unit]
        for _ in range(int(count)):
            yield dict(name=name, addr=start, len=length, alt=interface, mode=access)
            start += length


class DfuDevice:
    def __init__(self, device):
        self._usb = device
        self._features = None
        self.sectors = []
        config = device[0]
        config.set()
        for interface in config:
            description = usb.util.get_string(device, interface.iInterface) or ""
            if description.startswith(("@Internal Flash", "@OTP Memory")):
                self.sectors.extend(_regions(description, interface))
            elif description.startswith("@Device Feature"):
                self._features = interface

    def _send(self, request, block=0, data=b""):
        sent = self._usb.ctrl_transfer(0x21, request, block, self._index, data)
        if sent != len(data):
            raise RuntimeError(f"Short DFU control write: {sent} of {len(data)} bytes")

    def _receive(self, request, length, block=0):
        data = self._usb.ctrl_transfer(0xA1, request, block, self._index, length)
        if len(data) != length:
            raise RuntimeError(f"Short DFU control read: {len(data)} of {length} bytes")
        return bytes(data)

    def _select(self, interface):
        interface.set_altsetting()
        self._index = interface.bInterfaceNumber
        state = self._receive(_GETSTATE, 1)[0]
        if state == _ERROR:
            self._send(_CLRSTATUS)
        elif state in (_DOWNLOADED, _UPLOADED):
            self._send(_ABORT)
        elif state != _IDLE:
            raise RuntimeError(f"Unexpected STM32 DFU state {state}")
        if state != _IDLE:
            self._expect((_IDLE,))

    def _expect(self, allowed, pending=()):
        # Poll only GETSTATUS. Never repeat a download after an ambiguous result.
        deadline = time.monotonic() + 30
        while True:
            status = self._receive(_GETSTATUS, 6)
            state = status[4]
            if status[0] or state not in allowed + pending:
                raise RuntimeError(f"STM32 DFU status {status[0]}, state {state}")
            if state in allowed:
                return
            delay = int.from_bytes(status[1:4], "little") / 1000
            if time.monotonic() + delay >= deadline:
                raise TimeoutError(f"STM32 DFU still in state {state}")
            time.sleep(delay)

    def _download(self, block, data):
        self._send(_DNLOAD, block, data)
        self._expect((_DOWNLOADED,), (_SYNC, _BUSY))

    def _address(self, address):
        self._download(0, struct.pack("<BI", 0x21, address))
        self._send(_ABORT)
        self._expect((_IDLE,))

    def erase_sector(self, sector):
        self._select(sector["alt"])
        self._download(0, struct.pack("<BI", 0x41, sector["addr"]))

    def write_sector(self, sector, data):
        if len(data) != sector["len"]:
            raise ValueError("DFU write must cover a complete sector")
        self._select(sector["alt"])
        self._address(sector["addr"])
        for offset in range(0, len(data), _BLOCK_SIZE):
            self._download(2 + offset // _BLOCK_SIZE, data[offset:offset + _BLOCK_SIZE])

    def read_sector(self, sector):
        self._select(sector["alt"])
        self._address(sector["addr"])
        data = bytearray()
        for offset in range(0, sector["len"], _BLOCK_SIZE):
            size = min(_BLOCK_SIZE, sector["len"] - offset)
            data.extend(self._receive(_UPLOAD, size, 2 + offset // _BLOCK_SIZE))
        self._send(_ABORT)
        return data

    def jump_to_application(self, address):
        flash = next(s for s in self.sectors if s["name"] == "Internal Flash")
        self._select(flash["alt"])
        self._address(address)
        self._send(_DNLOAD)
        self._expect((_MANIFEST, _RESET), (_LEAVING,))

    def unprotect(self):
        if self._features is None:
            raise RuntimeError("No STM32 device feature interface")
        self._select(self._features)
        self._send(_DNLOAD, data=b"\x92")
        # ROM reports BUSY before mass erase and disconnects.
        self._expect((_BUSY,))
