"""The panel icon, through Ayatana or classic AppIndicator and GTK 3."""

from __future__ import annotations

import os
import time

from . import menu, timing
from .platforms.base import package_dir

REFRESH_SECONDS = 15


class Unavailable(Exception):
    pass


class Tray:
    def __init__(self, app):
        try:
            import gi

            gi.require_version("Gtk", "3.0")
            try:
                gi.require_version("AyatanaAppIndicator3", "0.1")
                from gi.repository import AyatanaAppIndicator3 as Indicator
            except (ValueError, ImportError):
                gi.require_version("AppIndicator3", "0.1")
                from gi.repository import AppIndicator3 as Indicator
            from gi.repository import GLib, Gtk
        except (ValueError, ImportError) as error:
            raise Unavailable(str(error)) from None
        if not Gtk.init_check(None)[0]:
            raise Unavailable("no display")
        self.app, self.gtk, self.glib = app, Gtk, GLib
        self._indicator_status = Indicator.IndicatorStatus
        self.indicator = Indicator.Indicator.new_with_path(
            "aoa", "aoa-idle", Indicator.IndicatorCategory.APPLICATION_STATUS, os.path.join(package_dir(), "assets")
        )
        self.indicator.set_status(Indicator.IndicatorStatus.ACTIVE)
        self.indicator.set_title("AoA")
        self._update()
        GLib.timeout_add_seconds(REFRESH_SECONDS, self._update)
        # Python runs signal handlers only between its own instructions, and
        # GTK's loop has none while it is idle.
        GLib.timeout_add_seconds(1, lambda: True)

    def refresh(self) -> None:
        self.glib.idle_add(self._update_once)

    def balloon(self, title: str, body: str) -> None:
        raise NotImplementedError  # notify-send does this on Linux.

    def run(self) -> None:
        self.gtk.main()

    def _update_once(self) -> bool:
        self._update()
        return False

    def _update(self) -> bool:
        if self.app.quitting():
            self.gtk.main_quit()
            return False
        status = self.app.status()
        running = status["running"]
        self.indicator.set_icon_full("aoa-awake" if running else "aoa-idle", menu.title(status, time.time()))
        self.indicator.set_label(timing.format_remaining(status["remaining"]) if running else "", "30d 23h")
        self.indicator.set_menu(self._build(menu.build(status, self.app.autostart(), time.time())))
        return True

    def _build(self, items):
        shell = self.gtk.Menu()
        for item in items:
            if not item.label:
                widget = self.gtk.SeparatorMenuItem()
            elif item.checked is not None:
                widget = self.gtk.CheckMenuItem(label=item.label)
                widget.set_active(item.checked)
            else:
                widget = self.gtk.MenuItem(label=item.label)
            if item.children:
                widget.set_submenu(self._build(item.children))
            elif item.action:
                widget.connect("activate", lambda _widget, action=item.action: self.app.act(action))
            elif item.label:
                widget.set_sensitive(False)
            shell.append(widget)
        shell.show_all()
        return shell
