"""The tray menu as data, so both trays show the same one."""

from __future__ import annotations

from dataclasses import dataclass, field

from . import timing


@dataclass
class Item:
    label: str = ""  # Empty: a separator.
    action: "tuple | None" = None
    checked: "bool | None" = None
    children: "list[Item]" = field(default_factory=list)


TOGGLES = (
    ("keep_screen_on", "Keep the screen on"),
    ("lock_on_lid_close", "Lock the screen on lid close"),
    ("mute_on_lid_close", "Mute audio on lid close"),
    ("low_power_on_lid_close", "Low power mode on lid close"),
    ("thermal_rules", "Heat rules"),
)


def build(status: dict, now: float) -> "list[Item]":
    config, autostart = status["config"], status["autostart"]
    running = status["running"]
    verb = "extend" if running else "start"
    items = [Item(title(status, now))]
    items += [Item(shorten(w)) for w in status["warnings"]]
    items += [Item(f"Waiting to undo: {p}") for p in status["pending"]]
    items.append(Item())
    if not running:
        items.append(Item(f"Start {timing.format_remaining(config['default_duration'])}", ("request", {"cmd": "start", "seconds": config["default_duration"]})))
    choices = [Item(timing.format_remaining(s), ("request", {"cmd": verb, "seconds": s})) for s in config["presets"]]
    choices.append(Item("No time limit", ("request", {"cmd": verb, "seconds": None})))
    if not status["endless"]:
        items.append(Item("Add time" if running else "Start for", children=choices))
    if running:
        items.append(Item("End session", ("request", {"cmd": "end"})))
    items += [Item("Open AoA", ("panel",)), Item()]
    toggles = [Item(label, ("request", {"cmd": "set", "name": key, "value": not config[key]}), config[key]) for key, label in TOGGLES]
    toggles.append(Item("Start at sign-in", ("request", {"cmd": "autostart", "on": not autostart}), autostart))
    items += [Item("Options", children=toggles), Item(), Item("Quit", ("request", {"cmd": "quit"}))]
    return items


def title(status: dict, now: float) -> str:
    if not status["running"]:
        return "AoA: no session"
    if status["endless"]:
        return f"Awake until you end it, {timing.format_remaining(status['elapsed'])} so far"
    return f"Awake until {timing.format_end(status['ends_at'], now)}, {timing.format_remaining(status['remaining'])} left"


def shorten(text: str, limit: int = 90) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "\u2026"
