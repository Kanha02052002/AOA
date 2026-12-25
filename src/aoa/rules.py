"""Battery and heat rules, as a pure decision over the current readings."""

from __future__ import annotations

from dataclasses import dataclass

NOMINAL, FAIR, SERIOUS, CRITICAL = range(4)
THERMAL_NAMES = ("nominal", "fair", "serious", "critical")
FAIR_MARGIN = 10


@dataclass(frozen=True)
class Battery:
    """`percent` is None on a machine with no battery, and also when a
    battery is `present` but its level could not be read."""

    present: bool = False
    percent: "int | None" = None
    on_ac: bool = True


class Heat:
    """Turns temperatures into a state. Critical ends a session, so one spike
    is not enough: it takes two readings in a row. `hot` stays set from
    serious until nominal."""

    def __init__(self):
        self.state, self.hot, self._over = NOMINAL, False, 0

    def read(self, celsius: "float | None", config) -> int:
        if celsius is None:
            self.state, self.hot, self._over = NOMINAL, False, 0
            return self.state
        self._over = self._over + 1 if celsius >= config.thermal_critical else 0
        if self._over >= 2:
            self.state = CRITICAL
        elif celsius >= config.thermal_serious:
            self.state = SERIOUS
        elif celsius >= config.thermal_serious - FAIR_MARGIN:
            self.state = FAIR
        else:
            self.state = NOMINAL
        if self.state >= SERIOUS:
            self.hot = True
        elif self.state == NOMINAL:
            self.hot = False
        return self.state


def end_reason(battery: Battery, misses: int, thermal: int, config) -> "str | None":
    """`battery`, `heat`, `battery-unreadable` or None. An end floor cannot
    be applied to a level nobody can read, so two misses in a row on battery
    end the session too."""
    if not battery.on_ac and battery.percent is not None and battery.percent < config.end_floor:
        return "battery"
    if config.thermal_rules and thermal == CRITICAL:
        return "heat"
    if battery.present and battery.percent is None and not battery.on_ac and misses >= 2 and config.end_floor > 0:
        return "battery-unreadable"
    return None


def low_power_cause(battery: Battery, thermal: int, hot: bool, lid_closed: bool, config) -> "str | None":
    """The strongest reason to be in low power mode now: heat, battery, lid."""
    if config.thermal_rules and (thermal >= SERIOUS or (config.thermal_hold and hot and thermal == FAIR)):
        return "heat"
    if battery.percent is not None and not battery.on_ac and battery.percent < config.low_power_floor:
        return "battery"
    if lid_closed and config.low_power_on_lid_close:
        return "lid"
    return None
