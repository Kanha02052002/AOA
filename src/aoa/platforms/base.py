"""What the engine needs from an operating system."""

from __future__ import annotations

import os
import sys

from ..config import exe_key
from ..rules import Battery


class Refused(Exception):
    """The OS said no. The message is shown to the user."""


class Waiting(Exception):
    """An undo that cannot happen yet, such as unmuting an unplugged output.
    It stays journaled but does not block an end, a quit or a new session."""


class Hold:
    """Something the OS drops by itself when this process dies."""

    def alive(self) -> bool:
        return True

    def release(self) -> None:
        pass


# Freezing one of these can hang the desktop or the machine, whatever the
# freeze list says.
NEVER_FREEZE = frozenset(
    """
    system registry idle csrss smss wininit winlogon services lsass lsaiso svchost dwm explorer fontdrvhost
    sihost ctfmon taskhostw runtimebroker shellexperiencehost startmenuexperiencehost searchhost searchui
    applicationframehost textinputhost logonui lockapp audiodg conhost openconsole windowsterminal cmd
    powershell pwsh wudfhost msmpeng securityhealthservice taskmgr
    init systemd systemd-logind dbus-daemon dbus-broker gnome-shell gnome-session-binary gdm-session-worker
    gsd-power mutter plasmashell kwin_wayland kwin_x11 ksmserver sddm lightdm xorg xwayland sway hyprland
    pipewire pipewire-pulse wireplumber pulseaudio polkitd upowerd networkmanager sshd bash zsh fish sh
    login sudo tmux screen systemd-inhibit powerprofilesctl aoa python python3 pythonw
    """.split()
)


def freezable(names: "list[str]") -> "set[str]":
    return {exe_key(n) for n in names} - NEVER_FREEZE


class Platform:
    name = "base"
    # True where a session leaves something behind if the app dies, so a
    # session must not start unless the backstop is armed.
    backstop_required = False

    # Staying awake
    def hold_awake(self, keep_screen_on: bool) -> Hold:
        raise NotImplementedError

    def plan_awake(self) -> "list[dict]":
        """Journal entries for persistent settings that still let the lid
        sleep the machine. Empty when nothing is left to change."""
        return []

    def awake_warnings(self, on_ac: bool) -> "list[str]":
        return []

    # Low power mode
    def plan_low_power(self) -> "list[dict]":
        return []

    def hold_low_power(self) -> "Hold | None":
        return None

    # Lid close
    def plan_mute(self) -> "list[dict]":
        return []

    def plan_freeze(self, names: "list[str]") -> "list[dict]":
        return []

    def lock_screen(self) -> None:
        raise NotImplementedError

    # Journal entries
    def apply(self, entry: dict) -> None:
        raise NotImplementedError

    def undo(self, entry: dict) -> None:
        """Put back what `apply` changed. Safe to repeat. Raises Refused or
        Waiting; a change someone else has since overridden is left alone."""
        raise NotImplementedError

    # Readings
    def battery(self) -> Battery:
        return Battery()

    def temperature(self) -> "float | None":
        return None

    def lid_closed(self) -> "bool | None":
        """None when the machine has no lid or will not say."""
        return None

    def external_display(self) -> bool:
        return False

    def watch_lid(self, callback) -> None:
        """Call `callback(closed)` from any thread on each change."""

    def unwatch_lid(self) -> None:
        pass

    # Ending with the lid closed
    def lid_should_sleep(self, entries: "list[dict]") -> bool:
        """Whether this machine normally sleeps when its lid is closed."""
        return False

    def suspend(self) -> None:
        raise NotImplementedError

    def notify(self, title: str, body: str, sound: bool) -> None:
        """Show a pop-up. Never blocks and never raises."""

    # Recovery and startup
    def arm_backstop(self, paths) -> None:
        raise NotImplementedError

    def disarm_backstop(self, paths) -> None:
        raise NotImplementedError

    def set_autostart(self, on: bool, command: "list[str]") -> None:
        raise NotImplementedError

    def autostart(self) -> bool:
        return False

    def doctor(self) -> "list[tuple[str, str]]":
        return []


def package_dir() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def command(*args: str, windowless: bool = True) -> "list[str]":
    """How to run this copy of AoA again, without a console on Windows."""
    python = sys.executable
    if windowless and sys.platform == "win32":
        candidate = os.path.join(os.path.dirname(python), "pythonw.exe")
        if os.path.exists(candidate):
            python = candidate
    return [python, package_dir(), *args]
