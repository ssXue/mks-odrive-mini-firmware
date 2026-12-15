"""Run from CI against a wheel using a disposable environment and no hardware."""

import os
import shutil
import subprocess
import sys
import tempfile
import venv
from pathlib import Path


LEGACY = "odrive==0.5.1.post0"
TESTS = Path(__file__).resolve().parent


def check(wheel, legacy_first):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        venv.create(root / "env", with_pip=True)
        binary = root / "env" / ("Scripts" if os.name == "nt" else "bin")
        python = binary / ("python.exe" if os.name == "nt" else "python")
        env = dict(os.environ, PATH=str(binary) + os.pathsep + os.environ["PATH"])
        env.pop("PYTHONPATH", None)

        def run(*args, stdin="", expect=0):
            if args[0] in ("odrivetool-eha", "odrivetool"):
                command = shutil.which(args[0], path=str(binary))
                if not command:
                    raise RuntimeError(f"Missing command {args[0]} in virtual environment")
                args = (command, *args[1:])
            result = subprocess.run(args, cwd=root, env=env, text=True, input=stdin,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=240)
            if result.returncode != expect:
                raise RuntimeError(f"{args} returned {result.returncode}\n{result.stdout}")
            return result.stdout

        def pip(*args):
            run(python, "-m", "pip", "--disable-pip-version-check", *args)

        def probe(code):
            return run(python, "-I", "-c", code)

        def mini():
            version = probe("import importlib.metadata as m; print(m.version('odrive-eha'))").strip()
            assert version == wheel.name.split("-")[1]
            assert run("odrivetool-eha", "--version").strip() == "odrivetool-eha " + version
            assert version in run(python, "-m", "odrive_eha", "--version")
            assert "HEX" in run("odrivetool-eha", "dfu", expect=2)
            assert "file not found" in run("odrivetool-eha", "dfu", "missing.hex", expect=1)
            probe("""
import sys
before = sys.path.copy()
import odrive_eha, odrive_eha.cli, odrive_eha.enums
assert 'odrive_eha.pyfibre.fibre.libfibre' not in sys.modules
from odrive_eha.pyfibre.fibre import libfibre, protocol
assert (libfibre.version.major, libfibre.version.minor) == (0, 1)
assert odrive_eha.enums.MOTOR_ERROR_UNBALANCED_PHASES == 1 << 35
assert sys.path == before and 'odrive' not in sys.modules and 'fibre' not in sys.modules
""")

        def legacy():
            assert "0.5.1.post0" in run("odrivetool", "--version")
            probe("import odrive, fibre; assert callable(odrive.find_any)")

        first, second = (LEGACY, wheel) if legacy_first else (wheel, LEGACY)
        print(f"Installing {first} then {second}", flush=True)
        pip("install", str(first))
        if legacy_first:
            legacy()
        else:
            mini()
            probe("from importlib.util import find_spec; assert find_spec('odrive') is find_spec('fibre') is None")
            for mode in ([], ["--no-ipython"]):
                output = run("odrivetool-eha", "--path", "usb:idVendor=0xffff,idProduct=0xffff", "shell", *mode,
                             stdin='print("motor error", MOTOR_ERROR_UNBALANCED_PHASES)\nexit()\n')
                if "motor error 34359738368" not in output or "Traceback" in output:
                    raise RuntimeError(output)
            for folder, pattern in [(TESTS, "test_*.py"), (TESTS.parent / "odrive_eha/tests", "test_config_restore.py")]:
                print(run(python, "-m", "unittest", "discover", "-s", folder, "-p", pattern), flush=True)
        pip("install", str(second))
        pip("check")
        legacy()
        mini()
        probe("""
from importlib.metadata import distribution
def owned(name):
    d = distribution(name)
    return {d.locate_file(f).resolve() for f in d.files}
assert not owned('odrive').intersection(owned('odrive-eha'))
""")
        for imports in (["import odrive, fibre", "import odrive_eha, odrive_eha.cli"],
                        ["import odrive_eha, odrive_eha.cli", "import odrive, fibre"]):
            probe("\n".join(imports) + """
from importlib.metadata import version
from odrive_eha.pyfibre import fibre as private
from odrive_eha.pyfibre.fibre import libfibre
from odrive_eha import shell, configuration, dfu
assert private is not fibre and private.Event is not fibre.Event
assert odrive.__version__ == '0.5.1.post0'
assert odrive_eha.__version__ == version('odrive-eha')
assert odrive_eha.find_any is not odrive.find_any
assert configuration.odrive is dfu.odrive is shell.odrive is odrive_eha
assert configuration.fibre is dfu.fibre is shell.fibre is private
""")
        if legacy_first:
            pip("uninstall", "-y", "odrive")
            mini()
            probe("from importlib.util import find_spec; assert find_spec('odrive') is find_spec('fibre') is None")
            # A damaged wheel must not silently find a system or legacy backend.
            native = Path(probe("from odrive_eha.pyfibre.fibre import libfibre; print(libfibre.lib._name)").strip())
            native.unlink()
            assert "odrivetool-eha" in run("odrivetool-eha", "--help")
            assert "odrivetool-eha" in run("odrivetool-eha", "--version")
            assert "Missing odrive_eha_fibre" in run("odrivetool-eha", "backup-config", expect=1)
        else:
            pip("uninstall", "-y", "odrive-eha")
            legacy()
            probe("from importlib.util import find_spec; assert find_spec('odrive_eha') is None")
        pip("check")
        print("Remaining package works after uninstall", flush=True)


if __name__ == "__main__":
    [wheel] = Path(sys.argv[1]).resolve().glob("odrive_eha-*.whl")
    check(wheel, legacy_first=True)
    check(wheel, legacy_first=False)
