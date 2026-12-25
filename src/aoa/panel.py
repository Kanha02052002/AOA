"""The control window: set a time, watch it count down, change settings.
It is a process of its own and talks to the app like the CLI does."""

from __future__ import annotations

import math
import queue
import sys
import threading
import time

from . import app, artwork, ipc, timing

try:
    import tkinter as tk
    from tkinter import font as tkfont
except ImportError:
    tk = None

INK, PANEL, FIELD, LINE = "#1B1F27", "#1B1F27", "#272D38", "#3A4250"
TEXT, SOFT, SUN, MOON, ALERT = "#EEF0F3", "#A3ACBA", "#F2A93B", "#8FA3B8", "#F0907A"
WIDTH, PAD = 340, 22
HOLD_MS = 700
POLL_MS = 1000

SWITCHES = (
    ("keep_screen_on", "Keep the screen on and unlocked"),
    ("mute_on_lid_close", "Mute audio when the lid closes"),
    ("lock_on_lid_close", "Lock the screen when the lid closes"),
    ("low_power_on_lid_close", "Low power mode when the lid closes"),
    ("thermal_rules", "Act on heat"),
)
FLOORS = (("low_power_floor", "Low power mode below"), ("end_floor", "End the session below"))


def parse_fields(days: str, hours: str, minutes: str) -> int:
    """Seconds from the three fields. Empty fields count as zero."""
    total = 0
    for text, unit in ((days, 86400), (hours, 3600), (minutes, 60)):
        text = text.strip()
        if text and not (text.isascii() and text.isdigit()):
            raise ValueError("Use whole numbers.")
        total += int(text or 0) * unit
    return total


class Panel:
    def __init__(self, root, paths):
        self.root, self.paths = root, paths
        self.status: "dict | None" = None
        self.view = ""
        self.tasks: "queue.Queue" = queue.Queue()
        self.answers: "queue.Queue" = queue.Queue()
        self.hold_from: "float | None" = None
        self.message = tk.StringVar()
        root.title("AoA")
        root.configure(bg=PANEL)
        root.resizable(False, False)
        root.bind("<Escape>", lambda _event: self.show("main") if self.view == "settings" else root.destroy())
        family = "Segoe UI" if sys.platform == "win32" else tkfont.nametofont("TkDefaultFont").actual("family")
        self.body, self.small = (family, 11), (family, 10)
        self.strong, self.huge = (family, 11, "bold"), (family, 34)
        self.frame = tk.Frame(root, bg=PANEL)
        self.frame.pack(fill="both", expand=True, padx=PAD, pady=PAD)
        self._label(self.frame, "Starting AoA\u2026", self.body, SOFT).pack()
        threading.Thread(target=self._work, daemon=True).start()
        self.send(None)
        root.after(50, self._drain)
        root.after(POLL_MS, self._poll)

    # Talking to the app, off the UI thread

    def _work(self) -> None:
        while True:
            message = self.tasks.get()
            try:
                if message is None:
                    app.ensure_running(self.paths)
                answer = ipc.ask(self.paths, message or {"cmd": "status"})
            except ipc.NotRunning as error:
                answer = {"ok": False, "message": str(error), "gone": True}
            self.answers.put((message, answer))

    def send(self, message: "dict | None") -> None:
        self.tasks.put(message)

    def _poll(self) -> None:
        if self.tasks.empty():
            self.send({"cmd": "status"})
        self.root.after(POLL_MS, self._poll)

    def _drain(self) -> None:
        while not self.answers.empty():
            message, answer = self.answers.get()
            if answer.get("gone"):
                if self.status is None:
                    self.message.set(answer["message"])
                    self._gone(answer["message"])
                    return
                self.root.destroy()  # AoA quit, and so does its window.
                return
            self.status = answer.get("status") or self.status
            if message and message["cmd"] != "status":
                self.message.set("" if answer["ok"] else answer["message"])
                if self.view == "settings":
                    self.show("settings")
            self._refresh()
        self.root.after(50, self._drain)

    def _gone(self, text: str) -> None:
        self._clear()
        self._label(self.frame, text, self.body, ALERT).pack()

    # Views

    def _clear(self) -> None:
        for child in self.frame.winfo_children():
            child.destroy()
        tk.Frame(self.frame, bg=PANEL, width=WIDTH - 2 * PAD).pack()  # One width for every view.
        self.hold_from = None

    def show(self, view: str) -> None:
        self.view = view
        self._clear()
        if view == "settings":
            self._settings()
        elif self.status["running"]:
            self._running()
        else:
            self._idle()
        self.shown_running = self.status["running"]

    def _refresh(self) -> None:
        if not self.status:
            return
        if not self.view or (self.view == "main" and self.shown_running != self.status["running"]):
            self.show("main")
        if self.view == "main" and self.status["running"]:
            self.countdown.configure(text=timing.format_countdown(self.status["remaining"]))
            self.until.configure(text=f"Awake until {timing.format_end(self.status['ends_at'], time.time())}")
        if self.view == "main":
            notes = self.status["warnings"] + [f"Waiting to undo: {p}" for p in self.status["pending"]]
            self.notes.configure(text="\n".join(notes))

    def _head(self, awake: bool) -> None:
        row = tk.Frame(self.frame, bg=PANEL)
        row.pack(fill="x")
        mark = tk.Canvas(row, width=36, height=36, bg=PANEL, highlightthickness=0)
        self._mark(mark, 36, awake)
        mark.pack(side="left")
        self._button(row, "Settings", lambda: self.show("settings"), quiet=True).pack(side="right")

    def _mark(self, canvas, size: int, awake: bool) -> None:
        centre = size / 2

        def disc(x, y, radius, fill):
            canvas.create_oval(
                centre + (x - radius) * size, centre + (y - radius) * size, centre + (x + radius) * size, centre + (y + radius) * size, fill=fill, outline=""
            )

        if awake:
            disc(0, 0, 0.23, SUN)
            for step in range(8):
                x, y = math.cos(step * math.pi / 4), math.sin(step * math.pi / 4)
                canvas.create_line(*(centre + v * size for v in (x * 0.32, y * 0.32, x * 0.46, y * 0.46)), fill=SUN, width=max(size * 0.08, 2))
        else:
            disc(0, 0, 0.42, MOON)
            disc(0.17, -0.12, 0.34, PANEL)

    def _idle(self) -> None:
        self._head(False)
        self._label(self.frame, "Stay awake for", self.strong, TEXT).pack(anchor="w", pady=(18, 8))
        row = tk.Frame(self.frame, bg=PANEL)
        row.pack(fill="x")
        self.fields = []
        for index, name in enumerate(("days", "hours", "minutes")):
            cell = tk.Frame(row, bg=PANEL)
            cell.grid(row=0, column=index, padx=(0 if index == 0 else 8, 0), sticky="ew")
            row.columnconfigure(index, weight=1, uniform="field")
            entry = tk.Entry(cell, width=4, font=(self.body[0], 20), justify="center", bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat")
            entry.configure(highlightthickness=2, highlightbackground=FIELD, highlightcolor=SUN)
            entry.pack(fill="x", ipady=4)
            entry.bind("<Return>", lambda _event: self._start())
            self._label(cell, name, self.small, SOFT).pack(pady=(4, 0))
            self.fields.append(entry)
        self.fields[1].focus_set()
        default = timing.format_remaining(self.status["config"]["default_duration"])
        self._button(self.frame, "Start", self._start, main=True).pack(fill="x", pady=(16, 6))
        self._label(self.frame, f"Leave the fields empty for {default}.", self.small, SOFT).pack(anchor="w")
        self._foot()

    def _start(self) -> None:
        try:
            seconds = parse_fields(*(f.get() for f in self.fields)) or self.status["config"]["default_duration"]
        except ValueError as error:
            self.message.set(str(error))
            return
        self.message.set("")
        self.send({"cmd": "start", "seconds": seconds})

    def _running(self) -> None:
        self._head(True)
        self.countdown = self._label(self.frame, "", self.huge, TEXT)
        self.countdown.pack(anchor="w", pady=(10, 0))
        self.until = self._label(self.frame, "", self.body, SOFT)
        self.until.pack(anchor="w")
        row = tk.Frame(self.frame, bg=PANEL)
        row.pack(fill="x", pady=(16, 8))
        for index, seconds in enumerate((1800, 3600, 14400)):
            row.columnconfigure(index, weight=1, uniform="add")
            button = self._button(row, f"Add {timing.format_remaining(seconds)}", lambda s=seconds: self.send({"cmd": "extend", "seconds": s}))
            button.grid(row=0, column=index, padx=(0 if index == 0 else 8, 0), sticky="ew")
        self.end = tk.Canvas(self.frame, height=40, width=WIDTH - 2 * PAD, bg=FIELD, highlightthickness=2, highlightbackground=FIELD, highlightcolor=SUN, takefocus=1)
        self.end.pack(fill="x")
        self.end_fill = self.end.create_rectangle(0, 0, 0, 44, fill=LINE, outline="")
        self.end.create_text((WIDTH - 2 * PAD) / 2 + 2, 22, text="Hold to end", fill=TEXT, font=self.body)
        self.end.bind("<ButtonPress-1>", self._hold_begin)
        self.end.bind("<ButtonRelease-1>", self._hold_stop)
        self.end.bind("<Leave>", self._hold_stop)
        self.end.bind("<Return>", lambda _event: self.send({"cmd": "end"}))
        self._foot()

    def _hold_begin(self, _event) -> None:
        self.hold_from = time.monotonic()
        self._hold_step()

    def _hold_stop(self, _event) -> None:
        self.hold_from = None
        self.end.coords(self.end_fill, 0, 0, 0, 44)

    def _hold_step(self) -> None:
        if self.hold_from is None:
            return
        done = min((time.monotonic() - self.hold_from) * 1000 / HOLD_MS, 1)
        self.end.coords(self.end_fill, 0, 0, done * (WIDTH - 2 * PAD + 4), 44)
        if done >= 1:
            self.hold_from = None
            self.send({"cmd": "end"})
        else:
            self.root.after(16, self._hold_step)

    def _foot(self) -> None:
        tk.Label(self.frame, textvariable=self.message, font=self.small, fg=ALERT, bg=PANEL, justify="left", wraplength=WIDTH - 2 * PAD).pack(anchor="w")
        self.notes = self._label(self.frame, "", self.small, SUN)
        self.notes.pack(anchor="w")

    def _settings(self) -> None:
        config = self.status["config"]
        row = tk.Frame(self.frame, bg=PANEL)
        row.pack(fill="x", pady=(0, 10))
        self._label(row, "Settings", self.strong, TEXT).pack(side="left")
        self._button(row, "Done", lambda: self.show("main"), quiet=True).pack(side="right")
        for key, text in SWITCHES:
            value = tk.BooleanVar(value=config[key])
            box = tk.Checkbutton(self.frame, text=text, variable=value, font=self.body, fg=TEXT, bg=PANEL, selectcolor=FIELD, anchor="w")
            box.configure(activebackground=PANEL, activeforeground=TEXT, highlightthickness=1, highlightbackground=PANEL, highlightcolor=SUN, bd=0)
            box.configure(command=lambda k=key, v=value: self._set(k, v.get()))
            box.value = value  # Tk holds only the name; without this it is collected.
            box.pack(fill="x", pady=2)
        for key, text in FLOORS:
            choices = sorted({*range(0, 100, 5), config[key]})
            self._choice(text, {("never" if c == 0 else f"{c}%"): c for c in choices}, config[key], key)
        lengths = sorted({*config["presets"], config["default_duration"]})
        self._choice("Default session", {timing.format_remaining(s): s for s in lengths}, config["default_duration"], "default_duration")
        self._label(self.frame, "Apps to freeze when the lid closes", self.body, TEXT).pack(anchor="w", pady=(12, 4))
        entry = tk.Entry(self.frame, font=self.body, bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat")
        entry.configure(highlightthickness=2, highlightbackground=FIELD, highlightcolor=SUN)
        entry.insert(0, ", ".join(config["freeze_list"]))
        entry.pack(fill="x", ipady=4)

        def save(_event=None):
            names = [n.strip() for n in entry.get().split(",") if n.strip()]
            if names != self.status["config"]["freeze_list"]:
                self._set("freeze_list", names)

        entry.bind("<Return>", save)
        entry.bind("<FocusOut>", save)
        self._label(self.frame, "Program names, separated by commas.", self.small, SOFT).pack(anchor="w", pady=(4, 0))
        tk.Label(self.frame, textvariable=self.message, font=self.small, fg=ALERT, bg=PANEL, justify="left", wraplength=WIDTH - 2 * PAD).pack(anchor="w")

    def _choice(self, text: str, choices: dict, current, key: str) -> None:
        row = tk.Frame(self.frame, bg=PANEL)
        row.pack(fill="x", pady=(8, 0))
        self._label(row, text, self.body, TEXT).pack(side="left")
        shown = tk.StringVar(value=next(label for label, value in choices.items() if value == current))
        picker = tk.OptionMenu(row, shown, *choices, command=lambda label: self._set(key, choices[label]))
        picker.configure(indicatoron=False, padx=12, font=self.body, bg=FIELD, fg=TEXT, activebackground=LINE, activeforeground=TEXT, relief="flat", bd=0, highlightthickness=1, highlightbackground=PANEL, highlightcolor=SUN)
        picker["menu"].configure(font=self.body, bg=FIELD, fg=TEXT, activebackground=LINE, activeforeground=TEXT, bd=0)
        picker.value = shown
        picker.pack(side="right")

    def _set(self, name: str, value) -> None:
        self.message.set("")
        self.send({"cmd": "set", "name": name, "value": value})

    # Widgets

    def _label(self, parent, text: str, font, color: str):
        return tk.Label(parent, text=text, font=font, fg=color, bg=PANEL, justify="left", wraplength=WIDTH - 2 * PAD)

    def _button(self, parent, text: str, action, main: bool = False, quiet: bool = False):
        back, front = (SUN, INK) if main else (PANEL, SOFT) if quiet else (FIELD, TEXT)
        button = tk.Button(parent, text=text, command=action, font=self.strong if main else self.body, bg=back, fg=front, relief="flat", bd=0, padx=10, pady=8 if main else 6)
        button.configure(activebackground="#FFC266" if main else LINE, activeforeground=INK if main else TEXT, highlightthickness=2, highlightbackground=PANEL, highlightcolor=TEXT)
        button.bind("<Return>", lambda _event: action())
        return button


def main(paths) -> int:
    if tk is None:
        print("aoa: the control window needs Tk (on Debian and Ubuntu: sudo apt install python3-tk)", file=sys.stderr)
        return 1
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    try:
        root = tk.Tk(className="aoa")
    except tk.TclError as error:
        print(f"aoa: no window: {error}", file=sys.stderr)
        return 1
    size = 64
    pixels = artwork.bgra(size, True)
    image = tk.PhotoImage(width=size, height=size)
    for y in range(size):
        for x in range(size):
            blue, green, red, alpha = pixels[(y * size + x) * 4 :][:4]
            if alpha > 127:
                image.put(f"#{red * 255 // alpha:02x}{green * 255 // alpha:02x}{blue * 255 // alpha:02x}", (x, y))
    root.iconphoto(True, image)
    Panel(root, paths)
    root.mainloop()
    return 0
