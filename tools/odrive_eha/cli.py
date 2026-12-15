"""Command line entry point for the MKS ODrive MINI."""

import argparse
import platform
import subprocess
import sys
import time
from pathlib import Path

import odrive_eha as odrive
from .utils import OperationAbortedException


def _parser():
    parser = argparse.ArgumentParser(
        prog="odrivetool-eha",
        description="MKS ODrive MINI USB tools. The default command is shell.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {odrive.__version__}")
    parser.add_argument("-p", "--path", default=odrive.default_search_path,
                        help="Fibre discovery path (defaults to ODrive USB)")
    parser.add_argument("-s", "--serial-number", help="Select a device by hexadecimal serial number")
    parser.add_argument("-v", "--verbose", action="store_true", help="Print debug information")
    parser.set_defaults(command="shell", no_ipython=False)
    commands = parser.add_subparsers(dest="command")
    shell = commands.add_parser("shell", help="Start an interactive Python shell")
    shell.add_argument("--no-ipython", action="store_true", help="Use the regular Python shell")
    dfu = commands.add_parser("dfu", help="Flash a local MINI firmware image over USB")
    dfu.add_argument("file", metavar="HEX", type=Path,
                     help="Local Intel HEX for this board. Check the hardware revision before flashing.")
    commands.add_parser("unlock", help="Remove read-out protection in DFU mode (erases flash)")
    for action in ("backup", "restore"):
        config = commands.add_parser(f"{action}-config", help=f"{action.capitalize()} configuration as JSON")
        config.add_argument("file", nargs="?", help="JSON path, defaults to a per-device odrive-eha temporary file")
    commands.add_parser("liveplotter", help="Plot encoder positions")
    commands.add_parser("drv-status", help="Show DRV8301 status")
    commands.add_parser("rate-test", help="Measure USB throughput")
    commands.add_parser("udev-setup", help="Explicitly install Linux USB access rules")
    return parser


def _setup_udev_rules():
    if platform.system() != "Linux":
        raise RuntimeError("udev-setup requires Linux")
    path = Path("/etc/udev/rules.d/91-odrive.rules")
    rules = (
        'SUBSYSTEM=="usb", ATTR{idVendor}=="1209", ATTR{idProduct}=="0d3[0-9]", MODE="0666", ENV{ID_MM_DEVICE_IGNORE}="1"\n'
        'SUBSYSTEM=="usb", ATTR{idVendor}=="0483", ATTR{idProduct}=="df11", MODE="0666"\n'
    )
    try:
        with path.open("x") as file:
            file.write(rules)
    except FileExistsError:
        if path.read_text() != rules:
            raise RuntimeError(f"Existing rules differ, leaving {path} unchanged") from None
    subprocess.run(["udevadm", "control", "--reload-rules"], check=True)
    subprocess.run(["udevadm", "trigger", "--subsystem-match=usb"], check=True)
    print(f"USB access rules active at {path}")


def _run(args, logger, shutdown):
    if args.command == "udev-setup":
        _setup_udev_rules()
        return

    if args.command in ("dfu", "unlock") and args.path != odrive.default_usb_search_path:
        raise ValueError("DFU uses USB only. Select the device with --serial-number.")

    if args.command in (None, "shell", "dfu", "unlock"):
        print(f"odrivetool-eha {odrive.__version__}", flush=True)
        if args.command in (None, "shell"):
            from .shell import launch_shell
            launch_shell(args, logger)
        elif args.command == "dfu":
            from .dfu import launch_dfu
            launch_dfu(args, logger, shutdown)
        else:
            from .dfu import unlock_device
            unlock_device(args.serial_number, shutdown)
        return

    print("Waiting for ODrive...", flush=True)
    device = odrive.find_any(path=args.path, serial_number=args.serial_number, cancellation_token=shutdown)
    if device is None:
        raise OperationAbortedException()
    if args.command == "backup-config":
        from .configuration import backup_config
        backup_config(device, args.file, logger)
    elif args.command == "restore-config":
        from .configuration import restore_config
        restore_config(device, args.file, logger, path=args.path, cancellation_token=shutdown)
    elif args.command == "liveplotter":
        from .utils import start_liveplotter
        done = start_liveplotter(lambda: [device.axis0.encoder.pos_estimate, device.axis1.encoder.pos_estimate])
        print("Showing plot. Press Ctrl+C to exit.")
        while not done.is_set():
            time.sleep(1)
    elif args.command == "drv-status":
        from .utils import print_drv_regs
        print_drv_regs("Motor 0", device.axis0.motor)
        print_drv_regs("Motor 1", device.axis1.motor)
    elif args.command == "rate-test":
        from .utils import rate_test
        rate_test(device)


def main(argv=None):
    args = _parser().parse_args(argv)
    from .pyfibre.fibre import Event, Logger
    shutdown = Event()
    try:
        _run(args, Logger(verbose=args.verbose), shutdown)
    except OperationAbortedException:
        print("Operation aborted.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except (ValueError, ImportError, OSError, RuntimeError, subprocess.CalledProcessError) as error:
        if args.verbose:
            raise
        print(f"odrivetool-eha: {error}", file=sys.stderr)
        return 1
    finally:
        shutdown.set()
    return 0
