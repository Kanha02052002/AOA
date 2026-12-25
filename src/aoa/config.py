"""User settings, saved as config.json. A missing or invalid key falls back
to its default, so a bad edit never costs the rest of the file."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields

FLOOR_STEP = 5
HOUR = 3600


@dataclass
class Config:
    presets: list = field(default_factory=lambda: [1800, HOUR, 2 * HOUR, 4 * HOUR, 8 * HOUR, 12 * HOUR, 24 * HOUR, 72 * HOUR])
    default_duration: int = 4 * HOUR
    max_duration: int = 30 * 24 * HOUR
    # Hold the display on for the whole session, so it never idles into the lock screen.
    keep_screen_on: bool = False
    # Lid close
    lock_on_lid_close: bool = False
    mute_on_lid_close: bool = True
    low_power_on_lid_close: bool = True
    # Executable names without .exe, any case. Empty: freeze nothing.
    freeze_list: list = field(default_factory=lambda: ["slack", "whatsapp", "whatsapp.root", "discord"])
    # Battery percentages that apply on battery power. end_floor 0 turns the end off.
    low_power_floor: int = 40
    end_floor: int = 10
    # Heat, in degrees Celsius, where the machine reports a temperature.
    thermal_rules: bool = True
    thermal_hold: bool = True
    thermal_serious: int = 90
    thermal_critical: int = 100
    # Notifications. The history in the window keeps everything either way.
    notify_session: bool = True
    notify_power: bool = True
    notify_problems: bool = True
    notify_sound: bool = False
    remind_before: int = 300  # Seconds before the end; 0 for no reminder.

    @staticmethod
    def from_json(raw) -> "tuple[Config, list[str]]":
        config, problems = Config(), []
        if not isinstance(raw, dict):
            return config, ["config.json is not an object; using the defaults"]
        for f in fields(Config):
            if f.name in raw:
                try:
                    setattr(config, f.name, check(f.name, raw[f.name]))
                except ValueError as error:
                    problems.append(f"config.json: {error}; using the default")
        problems += config.normalize()
        return config, problems

    def to_json(self) -> dict:
        return asdict(self)

    def set(self, name: str, value) -> None:
        """Set one key as the settings UI does: moving one floor past the
        other pushes the other along."""
        setattr(self, name, check(name, value))
        if name == "low_power_floor" and self.end_floor and self.end_floor >= self.low_power_floor:
            self.end_floor = max(self.low_power_floor - FLOOR_STEP, 0)
        if name == "thermal_serious" and self.thermal_critical <= self.thermal_serious:
            self.thermal_critical = self.thermal_serious + FLOOR_STEP
        if name == "thermal_critical" and self.thermal_critical <= self.thermal_serious:
            self.thermal_serious = self.thermal_critical - FLOOR_STEP
        self.normalize()

    def normalize(self) -> "list[str]":
        """Keep a non-zero end floor below the low power floor, by raising
        the latter and never by lowering the end the user asked for."""
        problems = []
        if self.end_floor and self.end_floor >= self.low_power_floor:
            self.low_power_floor = min(self.end_floor + FLOOR_STEP, 100)
            problems.append(f"low_power_floor raised to {self.low_power_floor} to stay above end_floor")
        if self.thermal_critical <= self.thermal_serious:
            self.thermal_critical = self.thermal_serious + FLOOR_STEP
            problems.append(f"thermal_critical raised to {self.thermal_critical} to stay above thermal_serious")
        return problems


_RANGES = {
    "default_duration": (60, 2**31 - 1),
    "max_duration": (60, 365 * 24 * HOUR),
    "low_power_floor": (0, 100),
    "remind_before": (0, 24 * HOUR),
    "end_floor": (0, 100 - FLOOR_STEP),
    "thermal_serious": (50, 110),
    "thermal_critical": (55, 115),
}


def check(name: str, value):
    """Return `value` if it is valid for `name`, else raise ValueError."""
    defaults = {f.name: getattr(_DEFAULT, f.name) for f in fields(Config)}
    if name not in defaults:
        raise ValueError(f"unknown setting {name}")
    if isinstance(defaults[name], bool):
        if not isinstance(value, bool):
            raise ValueError(f"{name} must be true or false")
        return value
    if name in _RANGES:
        low, high = _RANGES[name]
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ValueError(f"{name} must be a whole number from {low} to {high}")
        return value
    if not isinstance(value, list):
        raise ValueError(f"{name} must be a list")
    if name == "presets":
        if not value or any(isinstance(v, bool) or not isinstance(v, int) or v < 60 for v in value):
            raise ValueError("list at least one time, each of a minute or more")
        return sorted(set(value))
    if any(not isinstance(v, str) or not v.strip() for v in value):
        raise ValueError(f"{name} must list names")
    return list(dict.fromkeys(exe_key(v) for v in value))


def exe_key(name: str) -> str:
    name = name.strip().lower()
    return name[:-4] if name.endswith(".exe") else name


_DEFAULT = Config()
