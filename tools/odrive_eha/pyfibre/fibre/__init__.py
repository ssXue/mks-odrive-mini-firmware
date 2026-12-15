"""Keep utility imports independent of the native USB backend."""

from importlib import import_module

from .utils import Event, Logger, TimeoutError


def __getattr__(name):
    if name == "libfibre":
        return import_module(".libfibre", __name__)
    if name in ("Domain", "ObjectLostError"):
        from . import libfibre
        return getattr(libfibre, name)
    if name == "launch_shell":
        from .shell import launch_shell
        return launch_shell
    raise AttributeError(name)
