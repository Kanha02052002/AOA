"""The `aoa` command."""

from __future__ import annotations

import argparse
import json
import sys
import time

from . import __version__, app, ipc, platforms
from .config import Config, check
from .platforms.base import Refused, command
from .recovery import run_backstop
from .store import FileLock, LockBusy, Log, Paths, read_json, write_json
from .timing import length_to_json, parse_duration, parse_length


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="aoa", description="Keep this laptop awake for a set time, lid open or closed.")
    top.add_argument("--version", action="version", version=f"aoa {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--home", help=argparse.SUPPRESS)
    commands = top.add_subparsers(dest="command", metavar="command", required=True)

    def add(name, text, **options):
        return commands.add_parser(name, help=text, description=text, parents=[common], **options)

    start = add("start", "start a session, launching AoA if needed")
    start.add_argument("duration", nargs="*", help="90m, 2h, 1h30m, seconds, or forever for no time limit; default: the default_duration setting")
    add("extend", "add time to the running session").add_argument("duration", nargs="+", help="30m, 2h, or forever to remove the time limit")
    add("end", "end the session and undo its changes")
    add("status", "show the session").add_argument("--json", action="store_true")
    add("panel", "open the control window")
    add("activity", "show recent notifications")
    run = add("run", "run AoA in the foreground")
    run.add_argument("--headless", action="store_true", help="no tray icon; log to the terminal")
    run.add_argument("--simulate-lid", action="store_true", help="allow `aoa lid closed` and `aoa lid open`")
    add("quit", "end the session and stop AoA")
    config = add("config", "show settings, or change one")
    config.add_argument("name", nargs="?")
    config.add_argument("value", nargs="?", help="JSON, or a comma-separated list for list settings")
    add("autostart", "start AoA at sign-in").add_argument("state", choices=["on", "off", "status"])
    recover = add("recover", "undo what an interrupted session left behind")
    recover.add_argument("--discard", action="store_true", help="give up on changes that cannot be undone")
    add("doctor", "show what AoA can do on this computer; changes nothing")
    add("lid", "pretend the lid moved (needs run --simulate-lid)").add_argument("state", choices=["closed", "open"])
    commands.add_parser("backstop", parents=[common])
    return top


def parse_value(name: str, text: str):
    if isinstance(getattr(Config(), name, None), list) and not text.lstrip().startswith("["):
        parts = [p.strip() for p in text.split(",") if p.strip()]
        return [parse_duration(p) for p in parts] if name == "presets" else parts
    if name in ("default_duration", "max_duration") or name == "remind_before" and text != "0":
        return parse_duration(text)
    try:
        return json.loads({"on": "true", "off": "false"}.get(text.lower(), text))
    except ValueError:
        raise ValueError(f"cannot read {text!r} as a value for {name}") from None


def main(argv: "list[str] | None" = None) -> int:
    options = parser().parse_args(argv)
    try:
        return dispatch(options)
    except ipc.NotRunning as error:
        print(f"aoa: {error}", file=sys.stderr)
        return 1
    except (ValueError, Refused, OSError) as error:
        print(f"aoa: {error}", file=sys.stderr)
        return 2 if isinstance(error, ValueError) else 1
    except LockBusy:
        print("aoa: AoA is still shutting down", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def dispatch(options) -> int:
    paths = Paths(options.home).ensure()
    name = options.command

    def ask(message: dict) -> int:
        answer = ipc.ask(paths, message)
        print(answer["message"] if answer["ok"] else f"aoa: {answer['message']}", file=sys.stdout if answer["ok"] else sys.stderr)
        return 0 if answer["ok"] else 1

    if name == "run":
        return app.App(platforms.current(), paths, echo=options.headless, simulate_lid=options.simulate_lid).run(options.headless)
    if name == "backstop":
        return run_backstop(platforms.current(), paths, Log(paths.log))
    if name == "panel":
        from .panel import main as panel

        return panel(paths)
    if name == "start":
        if options.duration:
            seconds = parse_length(" ".join(options.duration))
        else:
            seconds = Config.from_json(read_json(paths.config) or {})[0].default_duration
        app.ensure_running(paths)
        return ask({"cmd": "start", "seconds": length_to_json(seconds)})
    if name == "extend":
        return ask({"cmd": "extend", "seconds": length_to_json(parse_length(" ".join(options.duration)))})
    if name == "status":
        return show_status(paths, options.json)
    if name == "activity":
        answer = ipc.ask(paths, {"cmd": "activity"})
        for item in answer.get("items", []):
            print(f"{time.strftime('%d %b %H:%M', time.localtime(item['time']))}  {item['title']}: {item['body']}")
        if not answer.get("items"):
            print("nothing yet")
        return 0
    if name == "end":
        return ask({"cmd": "end"})
    if name == "quit":
        code = ask({"cmd": "quit"})
        if code == 0:
            # Return once the process is gone, so an uninstall can delete its files.
            with FileLock(paths.app_lock).held(timeout=10):
                pass
        return code
    if name == "lid":
        return ask({"cmd": "lid", "state": options.state})
    if name == "recover":
        app.ensure_running(paths)
        return ask({"cmd": "recover", "discard": options.discard})
    if name == "config":
        return configure(paths, options, ask)
    if name == "autostart":
        platform = platforms.current()
        if options.state != "status":
            platform.set_autostart(options.state == "on", command("run"))
        print("on" if platform.autostart() else "off")
        return 0
    if name == "doctor":
        platform = platforms.current()
        battery, heat, lid = platform.battery(), platform.temperature(), platform.lid_closed()
        level = "none" if not battery.present else "unreadable" if battery.percent is None else f"{battery.percent}%"
        rows = [
            ("System", platform.name),
            ("App", "running" if app.is_running(paths) else "not running"),
            ("Lid", {None: "none, or not reported", True: "closed", False: "open"}[lid]),
            ("Battery", level + (", plugged in" if battery.on_ac else ", on battery")),
            ("Temperature", "not reported, so the heat rules do nothing" if heat is None else f"{heat:.0f} C"),
            ("External display", "yes" if platform.external_display() else "no"),
            *platform.doctor(),
            ("Settings", str(paths.config)),
            ("Log", str(paths.log)),
        ]
        width = max(len(label) for label, _ in rows)
        for label, value in rows:
            print(f"{label:<{width}}  {value}")
        return 0
    raise AssertionError(name)


def show_status(paths: Paths, as_json: bool) -> int:
    try:
        answer = ipc.ask(paths, {"cmd": "status"})
    except ipc.NotRunning:
        if not as_json:
            raise
        print(json.dumps({"app": False, "running": False}))
        return 0
    status = answer.get("status")
    if not status:
        raise OSError(answer["message"])
    if as_json:
        print(json.dumps({"app": True, **status}, indent=2))
        return 0
    print(answer["message"])
    if not status["running"]:
        for warning in status["warnings"]:
            print(f"warning: {warning}")
    for label in status["pending"]:
        print(f"waiting to undo: {label}")
    return 0


def configure(paths: Paths, options, ask) -> int:
    if options.name is None or options.value is None:
        config, problems = Config.from_json(read_json(paths.config) or {})
        for problem in problems:
            print(f"warning: {problem}", file=sys.stderr)
        values = config.to_json()
        if options.name and options.name not in values:
            raise ValueError(f"unknown setting {options.name}")
        for key, value in values.items():
            if options.name in (None, key):
                print(json.dumps(value) if options.name else f"{key} = {json.dumps(value)}")
        return 0
    if options.name not in Config().to_json():
        raise ValueError(f"unknown setting {options.name}")
    value = check(options.name, parse_value(options.name, options.value))
    try:
        return ask({"cmd": "set", "name": options.name, "value": value})
    except ipc.NotRunning:
        config, _ = Config.from_json(read_json(paths.config) or {})
        config.set(options.name, value)
        write_json(paths.config, config.to_json())
        print(f"{options.name} = {json.dumps(getattr(config, options.name))}")
        return 0
