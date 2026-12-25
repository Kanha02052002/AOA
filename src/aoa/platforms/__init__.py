import sys


def current():
    """The platform for this machine. Imported late: each module only loads
    on its own OS."""
    if sys.platform == "win32":
        from .windows import Windows

        return Windows()
    if sys.platform.startswith("linux"):
        from .linux import Linux

        return Linux()
    raise SystemExit("AoA runs on Windows and Linux. For macOS, see https://github.com/krishhgg/Insomnia")
