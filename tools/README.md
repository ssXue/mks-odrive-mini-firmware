# odrive-eha

Python USB tools for the [MKS ODrive MINI](https://github.com/ssXue/mks-odrive-mini-firmware)
running MINI firmware 0.5.8. Use Python 3.10 or newer.

## Install alongside the legacy tools

```sh
python -m pip install odrive==0.5.1.post0 odrive-eha==0.5.8
odrivetool --version
odrivetool-eha --version
```

| Firmware | Distribution | Python import | Shell |
| --- | --- | --- | --- |
| Legacy | `odrive==0.5.1.post0` | `import odrive` | `odrivetool` |
| MINI 0.5.8 | `odrive-eha==0.5.8` | `import odrive_eha` | `odrivetool-eha` or `python -m odrive_eha` |

To install the MINI tools alone, omit `odrive==0.5.1.post0`. The older wheel attached
to the firmware release was named `odrive-0.5.8` and occupies the legacy package name.
Installing the two pinned versions above replaces that wheel. Back up configuration
files before migrating. The two tools have separate default temporary backup names.

The platform wheels include the matching Fibre USB client. The Python dependency
`libusb-package` supplies libusb. On Windows configure WinUSB for the native
ODrive interface. On Linux, if access is denied, review the shared USB permissions
before running `sudo "$(command -v odrivetool-eha)" udev-setup`. This grants all
local users access to matching ODrive and STM32 DFU devices. Existing custom
rules are preserved. Installing the Python package never installs udev rules.

## Use the MINI tools

```python
import odrive_eha

board = odrive_eha.find_any(timeout=5)
if board is not None:
    print(board.fw_version_major, board.fw_version_minor, board.fw_version_revision)
```

Use one process at a time per device. Close any active shell before opening a
second connection. To select a board, place `--serial-number SERIAL` before the
subcommand. Use `odrivetool-eha --help` for the complete list of commands.

```sh
odrivetool-eha --serial-number SERIAL backup-config before.json
odrivetool-eha --serial-number SERIAL dfu MKS-ODrive-MINI-v0.5.8.hex
```

Download the matching [MINI release](https://github.com/ssXue/mks-odrive-mini-firmware/releases/tag/mks-fw-v0.5.8)
and verify the file and hardware before confirming. DFU requires a local HEX
file. Its address and vector checks cannot identify a board model or firmware version.
DFU erases internal flash, including saved settings. A device already in DFU mode
cannot be backed up. The tool retains the hardware-version check using OTP.
When started in normal mode with a saved configuration, the tool backs it up,
reconnects to the same serial number and verifies restored fields after reboot.
Keep your separate JSON file. To deliberately restore a legacy backup, pass its
path explicitly with `odrivetool-eha --serial-number SERIAL restore-config before.json`.

## Build from this repository

Install a C++17 compiler and libusb development headers. On Debian or Ubuntu use
`build-essential libusb-1.0-0-dev`. On macOS use Xcode Command Line Tools and
`brew install libusb`, then `export CMAKE_PREFIX_PATH="$(brew --prefix libusb)"`.
Windows builds use MinGW-w64 UCRT64, Ninja and libusb as configured in the
[Python workflow](https://github.com/ssXue/mks-odrive-mini-firmware/blob/main/.github/workflows/python-tools.yml).
From the repository root, run the following in a virtual environment.

```sh
python -m pip install build
python -m build
python tools/tests/check_install.py dist
```

For development, run `python -m pip install -r tools/requirements.txt` from the root.
Reinstall after editing the C++ client. The package version comes from
`tools/odrive_eha/__init__.py`. Release tags use `odrive-eha-v<version>` and
are independent of the firmware tags. The workflow builds and tests wheels
for Linux x86-64 and ARM64, Intel and Apple Silicon macOS, and Windows x64.
Use the source build on other compatible platforms with libusb development files.
