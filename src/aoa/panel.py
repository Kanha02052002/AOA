"""The window: set a time, watch it pass, read what happened, change settings.
It is a process of its own and talks to the app like the CLI does."""

from __future__ import annotations

import math
import queue
import sys
import threading
import time

from . import __version__, app, artwork, ipc, timing

try:
    import tkinter as tk

    from . import widgets as w
except ImportError:
    tk = None

WIDTH, HEIGHT, PAD = 380, 480, 24
POLL_MS = 1000
SEND_AFTER = 350  # Let a held stepper settle before saving.
MINUTE, HOUR, DAY = 60, 3600, 86400
TABS = ("Session", "Activity", "Settings")
STOPS = [
    *(m * MINUTE for m in (15, 30, 45, 60, 90, 120, 180, 240, 300, 360, 480, 600, 720, 1080)),
    *(d * DAY for d in (1, 1.5, 2, 3, 4, 5, 7, 10, 14, 21, 30, 60, 90, 180, 365)),
]
REMINDERS = (0, MINUTE, 5 * MINUTE, 10 * MINUTE, 15 * MINUTE, 30 * MINUTE, HOUR)


def stops(longest: int, *extra: int) -> "list[int]":
    """The lengths on the arc and in the settings, up to the longest session."""
    return sorted({int(s) for s in (*STOPS, *extra, longest) if s <= longest})


def place(seconds: float, marks: "list[int]") -> float:
    """Where a length sits on the arc, 0 to 1, between its nearest marks."""
    if len(marks) < 2 or seconds >= marks[-1]:
        return 1.0
    for index in range(1, len(marks)):
        if seconds < marks[index]:
            low, high = marks[index - 1], marks[index]
            return (index - 1 + max(seconds - low, 0) / (high - low)) / (len(marks) - 1)
    return 1.0


def day_name(moment: float, now: float) -> str:
    then, today = time.localtime(moment), time.localtime(now)
    if then[:3] == today[:3]:
        return "Today"
    if then[:3] == time.localtime(now - DAY)[:3]:
        return "Yesterday"
    return time.strftime("%A %d %B", then)


def length_name(seconds: float) -> str:
    return "No limit" if seconds == timing.NO_LIMIT else timing.format_remaining(seconds)


def sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


class Arc:
    """The sun on its way. Before a session, dragging it sets the length;
    during one, it crosses as the time passes."""

    DOTS, RADIUS, SUN = 49, 140, 32

    def __init__(self, panel, parent, at: float):
        self.kit, px = panel.kit, panel.kit.px
        self.at, self.running, self.endless, self.moved, self.dragging = at, False, False, None, False
        self.canvas = tk.Canvas(parent, width=px(WIDTH - 2 * PAD), height=px(196), bg=w.BACK, highlightthickness=0, bd=0)
        self.x, self.y, self.radius = px(WIDTH - 2 * PAD) / 2, px(160), px(self.RADIUS)
        self.images = [self.kit.shape(px(4), px(4), px(2), color) for color in ("#3A3A3F", w.SUN)]
        self.dots = [self.canvas.create_image(*self._point(i / (self.DOTS - 1)), image=self.images[0]) for i in range(self.DOTS)]
        self.ring_image = self.kit.shape(px(44), px(44), px(22), w.BACK, "#6B6B72", px(2))
        self.ring = self.canvas.create_image(0, 0, image=self.ring_image, state="hidden")
        self.sun = self.canvas.create_image(0, 0, image=panel.sun_image)
        self.figure = self.canvas.create_text(self.x, px(102), fill=w.TEXT, font=self.kit.figure)
        self.caption = self.canvas.create_text(self.x, px(142), fill=w.SOFT, font=self.kit.body)
        self.left = self.canvas.create_text(self.x - self.radius, px(194), fill=w.MUTED, font=self.kit.small, anchor="s")
        self.right = self.canvas.create_text(self.x + self.radius, px(194), fill=w.MUTED, font=self.kit.small, anchor="s")
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", lambda _event: setattr(self, "dragging", False))
        self.canvas.bind("<Motion>", self._hover)
        self.canvas.bind("<FocusIn>", lambda _event: self.canvas.itemconfigure(self.ring, state="normal" if self.kit.keyboard else "hidden"))
        self.canvas.bind("<FocusOut>", lambda _event: self.canvas.itemconfigure(self.ring, state="hidden"))
        self.canvas.bind("<Destroy>", lambda _event: self.kit.stop("sun"))
        self.draw()

    def _point(self, at: float) -> "tuple[float, float]":
        angle = math.pi * (1 - at)
        return self.x + self.radius * math.cos(angle), self.y - self.radius * math.sin(angle)

    def glide(self, at: float, duration: int = 420) -> None:
        start = self.at

        def step(t):
            self.at = start + (at - start) * t
            self.draw()

        self.kit.animate("sun", duration, step)

    def move(self, at: float) -> None:
        self.kit.stop("sun")
        self.at = at
        self.draw()

    def draw(self) -> None:
        x, y = self._point(self.at)
        self.canvas.coords(self.sun, x, y)
        self.canvas.coords(self.ring, x, y)
        gap = self.kit.px(self.SUN / 2 + 4) / (math.pi * self.radius)
        for index, dot in enumerate(self.dots):
            at = index / (self.DOTS - 1)
            # Lit: the time the computer stays awake.
            lit = self.endless or (at > self.at if self.running else at < self.at)
            self.canvas.itemconfigure(dot, image=self.images[lit], state="hidden" if abs(at - self.at) < gap else "normal")

    def _near(self, event) -> bool:
        x, y = self._point(self.at)
        off_arc = abs(math.hypot(event.x - self.x, event.y - self.y) - self.radius)
        return self.moved is not None and (math.hypot(event.x - x, event.y - y) < self.kit.px(26) or (off_arc < self.kit.px(12) and event.y <= self.y))

    def _hover(self, event) -> None:
        self.canvas.configure(cursor="hand2" if self._near(event) else "")

    def _press(self, event) -> None:
        self.dragging = self._near(event)
        self._drag(event)

    def _drag(self, event) -> None:
        if self.dragging and self.moved:
            angle = math.atan2(max(self.y - event.y, 0), event.x - self.x)
            self.moved(1 - angle / math.pi)


class Panel:
    def __init__(self, root, paths):
        self.root, self.paths = root, paths
        self.kit = w.Kit(root)
        px = self.kit.px
        self.status: "dict | None" = None
        self.read_at = 0.0  # When the status came, to count on between answers.
        self.view, self.running, self.endless = "", False, False
        self.tasks: "queue.Queue" = queue.Queue()
        self.answers: "queue.Queue" = queue.Queue()
        self.waiting, self.closing = 0, False
        self.edits: dict = {}  # Settings changed here and not sent yet.
        self.syncs: list = []  # What to refresh when a new status comes.
        self.fields: list = []
        self.chosen: "int | None" = None
        self.arc: "Arc | None" = None
        self.sun_at = 0.0
        self.toast: "tk.Canvas | None" = None
        size = px(Arc.SUN)
        self.sun_image = tk.PhotoImage(master=root, data=w.png(size, size, artwork.rgba(size, True)))
        root.title("AoA")
        root.configure(bg=w.BACK)
        root.geometry(f"{px(WIDTH)}x{px(HEIGHT)}")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda _event: self.close() if self.view in ("", "Session") else self.show("Session"))
        root.bind("<ButtonPress-1>", self._leave_field, add="+")
        self.tabs = Tabs(self)
        self.tabs.canvas.pack(fill="x")
        self.body = tk.Frame(root, bg=w.BACK)
        self.body.pack(fill="both", expand=True)
        self._label(self.body, "Starting AoA\u2026", w.SOFT).pack(padx=px(PAD), pady=px(PAD), anchor="w")
        threading.Thread(target=self._work, daemon=True).start()
        self.send(None)
        root.after(30, self._drain)
        root.after(POLL_MS, self._poll)
        root.after(200, self._tick)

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
        self.waiting += 1
        self.tasks.put(message)

    def _poll(self) -> None:
        if self.status and not self.waiting and not self.closing:
            self.send({"cmd": "status"})
        self.root.after(POLL_MS, self._poll)

    def _drain(self) -> None:
        while not self.answers.empty():
            message, answer = self.answers.get()
            self.waiting -= 1
            if not self.closing:
                self._answered(message, answer)
        if self.closing and not self.waiting:
            self.root.destroy()
            return
        self.root.after(30, self._drain)

    def _answered(self, message: "dict | None", answer: dict) -> None:
        if answer.get("gone"):
            if self.status:
                self.closing = True  # AoA quit, and so does its window.
            else:
                self._not_started(answer["message"])
            return
        self.status, self.read_at = answer["status"], time.monotonic()
        command = message["cmd"] if message else "status"
        if not answer["ok"]:
            self.say(answer["message"])
        if not self.view or (self.view == "Session" and (self.running, self.endless) != (self.status["running"], self.status["endless"])):
            self.show("Session")
        if command in ("activity", "activity-clear") and self.view == "Activity":
            self._list(answer["items"])
        elif self.view == "Activity" and self.newest != (self.status["latest"] or {}).get("id"):
            self._ask_activity()
        self.tabs.mark(self.status["unread"] > 0 and self.view != "Activity")
        if not self.waiting and not self.edits:
            for sync in self.syncs:
                sync()
        self._count()

    def _not_started(self, text: str) -> None:
        self._clear()
        px = self.kit.px
        self._label(self.body, sentence(text), w.TEXT).pack(padx=px(PAD), pady=(px(PAD), px(16)), anchor="w")
        w.Button(self.kit, self.body, "Try again", lambda: self.send(None)).pack(padx=px(PAD), fill="x")

    def close(self) -> None:
        """Closing keeps an edit that is not sent yet."""
        self._flush()
        self.closing = True
        self.root.withdraw()
        self.root.after(3000, self.root.destroy)

    def _tick(self) -> None:
        self._count()
        self.root.after(200, self._tick)

    # Views

    def _clear(self) -> None:
        self._flush()
        self.syncs, self.fields = [], []
        if self.arc:
            self.sun_at, self.arc = self.arc.at, None
        for child in self.body.winfo_children():
            child.destroy()
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.root.unbind(event)

    def show(self, view: str) -> None:
        if not self.status:
            return
        self._clear()
        self.view, self.running, self.endless = view, self.status["running"], self.status["endless"]
        self.tabs.select(view)
        {"Session": self._session, "Activity": self._activity, "Settings": self._settings}[view]()
        self._count()
        self._fit()

    def _leave_field(self, event) -> None:
        """A click elsewhere finishes typing, which Tk leaves to us."""
        if not isinstance(event.widget, (tk.Entry, w.Field)):
            self.root.focus_set()

    def _flush(self) -> None:
        for field in self.fields:
            field.save()
        for key in list(self.edits):
            self._send_edit(key)

    def _label(self, parent, text: str, color: str = "", font=None, width: int = WIDTH - 2 * PAD):
        return tk.Label(parent, text=text, font=font or self.kit.body, fg=color or w.TEXT, bg=w.BACK, justify="left", anchor="w", bd=0, padx=0, pady=0, wraplength=self.kit.px(width))

    def say(self, text: str) -> None:
        """A message over the bottom of the window, gone after a while."""
        px, wide = self.kit.px, self.kit.px(WIDTH - 32)
        self._hush()
        toast = self.toast = tk.Canvas(self.root, width=wide, bg=w.BACK, highlightthickness=0, bd=0)
        words = toast.create_text(px(32), px(12), text=sentence(text), fill=w.TEXT, font=self.kit.body, anchor="nw", width=wide - px(48))
        high = toast.bbox(words)[3] + px(12)
        toast.images = self.kit.shape(wide, high, px(10), w.HOVER, "#434348"), self.kit.shape(px(8), px(8), px(4), w.ALERT)
        toast.tag_lower(toast.create_image(0, 0, image=toast.images[0], anchor="nw"))
        toast.create_image(px(16), px(17), image=toast.images[1], anchor="nw")
        toast.configure(height=high)
        toast.bind("<Button-1>", lambda _event: self._hush())
        toast.place(relx=0.5, rely=1, y=-px(8), anchor="s")
        self.kit.animate("toast", w.FAST + 80, lambda t: toast.place(y=round(-px(8) - px(8) * t)))
        self.toast_job = self.root.after(3000 + 50 * len(text), self._hush)

    def _hush(self) -> None:
        if self.toast:
            self.kit.stop("toast")
            self.root.after_cancel(self.toast_job)
            self.toast.destroy()
            self.toast = None

    # Session

    def _session(self) -> None:
        px = self.kit.px
        page = tk.Frame(self.body, bg=w.BACK)
        page.pack(fill="both", expand=True, padx=px(PAD), pady=(px(12), px(16)))
        self.arc = Arc(self, page, self.sun_at)
        self.arc.running, self.arc.endless = self.running, self.endless
        self.arc.canvas.pack()
        self.foot = self._label(page, "", w.MUTED, self.kit.small)
        self.foot.pack(side="bottom", anchor="w")
        self.notes = self._label(page, "", w.SOFT, self.kit.small)
        self.notes.pack(side="bottom", anchor="w", pady=(px(12), px(8)))
        if self.running:
            self._running(page)
        else:
            self._idle(page)

    def _idle(self, page) -> None:
        kit, px, arc = self.kit, self.kit.px, self.arc
        arc.canvas.configure(takefocus=1)
        self.entry = tk.Entry(arc.canvas, font=kit.figure, fg=w.TEXT, bg=w.BACK, justify="center", relief="flat", bd=0, highlightthickness=0)
        self.entry.configure(insertbackground=w.SUN, insertwidth=px(2), selectbackground="#4A4A50", selectforeground=w.TEXT)
        arc.canvas.create_window(arc.x, px(102), window=self.entry, width=px(200))
        self.entry.bind("<KeyRelease>", self._typed)
        self.entry.bind("<Return>", lambda _event: self._start())
        self.entry.bind("<FocusIn>", lambda _event: self.entry.selection_range(0, "end"))
        for key, by in (("<Left>", -1), ("<Down>", -1), ("<Right>", 1), ("<Up>", 1)):
            arc.canvas.bind(key, lambda _event, d=by: self._nudge(d))
        arc.canvas.bind("<Return>", lambda _event: self._start())
        arc.moved = self._dragged
        config = self.status["config"]
        chosen = self.chosen or config["default_duration"]
        self._choose(chosen if chosen == timing.NO_LIMIT else min(chosen, config["max_duration"]), glide=True)
        w.Button(kit, page, "Start", self._start, "main", height=44).pack(fill="x", pady=(px(24), px(8)))
        w.Button(kit, page, "Start with no time limit", lambda: self._begin(timing.NO_LIMIT)).pack(fill="x", pady=(0, px(12)))
        self._label(page, "Drag the sun or type a time, like 1h 30m", w.MUTED, kit.small).pack()

    def _marks(self) -> "list[float]":
        """The stops on the arc. The far end is a session with no limit."""
        config = self.status["config"]
        return [*stops(config["max_duration"], *config["presets"], config["default_duration"]), timing.NO_LIMIT]

    def _choose(self, seconds: float, glide: bool = False) -> None:
        text = length_name(seconds)
        if self.entry.get() != text:
            self.entry.delete(0, "end")
            self.entry.insert(0, text)
        self.picked = seconds
        at = place(seconds, self._marks())
        self.arc.glide(at) if glide else self.arc.move(at)
        self._count()

    def _dragged(self, at: float) -> None:
        marks = self._marks()
        self.chosen = marks[round(at * (len(marks) - 1))]
        if self.chosen != self.picked:
            self._choose(self.chosen)

    def _nudge(self, by: int) -> None:
        marks, now = self._marks(), self.picked or 0
        beyond = [m for m in marks if (m > now if by > 0 else m < now)]
        if beyond:
            self.chosen = beyond[0] if by > 0 else beyond[-1]
            self._choose(self.chosen)

    def _typed(self, event) -> None:
        if event.keysym in ("Return", "Tab", "Escape"):
            return
        self.picked = self._parse()
        if self.picked:
            self.chosen = self.picked
            self.arc.glide(place(self.picked, self._marks()), w.FAST + 60)
        self._count()

    def _parse(self) -> "float | None":
        try:
            seconds = timing.parse_length(self.entry.get())
        except ValueError:
            return None
        if seconds == timing.NO_LIMIT:
            return seconds
        return seconds if timing.MINIMUM <= seconds <= self.status["config"]["max_duration"] else None

    def _start(self) -> None:
        if self.picked:
            self._begin(self.picked)
        else:
            self.entry.focus_set()

    def _begin(self, seconds: float) -> None:
        self.send({"cmd": "start", "seconds": timing.length_to_json(seconds)})

    def _running(self, page) -> None:
        kit, px = self.kit, self.kit.px
        end = w.HoldButton(kit, page, "Hold to end", lambda: self.send({"cmd": "end"}))
        if self.endless:
            end.pack(fill="x", pady=(px(24), 0))
            return
        row = tk.Frame(page, bg=w.BACK)
        row.pack(fill="x", pady=(px(24), px(8)))
        for index, seconds in enumerate((30 * MINUTE, HOUR, 4 * HOUR, None)):
            row.columnconfigure(index, weight=1, uniform="add")
            text = f"Add {timing.format_remaining(seconds)}" if seconds else "No limit"
            button = w.Button(kit, row, text, lambda s=seconds: self.send({"cmd": "extend", "seconds": s}), width=72)
            button.grid(row=0, column=index, padx=(px(8) if index else 0, 0), sticky="ew")
        end.pack(fill="x")

    def _count(self) -> None:
        """Everything on the first view that changes with time."""
        if self.view != "Session" or not self.arc:
            return
        status, arc, now = self.status, self.arc, time.time()
        if self.running:
            since = time.monotonic() - self.read_at
            if self.endless:  # The sun stands at its highest, and the time counts up.
                figure, at = timing.format_countdown(status["elapsed"] + since), 0.5
                texts = {arc.caption: "Awake until you end it", arc.left: timing.format_end(now - status["elapsed"] - since, now), arc.right: "No limit"}
            else:
                left = max(status["remaining"] - since, 0)
                figure, at = timing.format_countdown(left), 1 - left / max(status["length"], left, 1)
                texts = {
                    arc.caption: f"Awake until {timing.format_end(status['ends_at'], now)}",
                    arc.left: timing.format_end(status["ends_at"] - status["length"], now),
                    arc.right: timing.format_end(status["ends_at"], now),
                }
            arc.canvas.itemconfigure(arc.figure, text=figure, font=self.kit.figure if len(figure) < 9 else self.kit.figure_small)
            if "sun" not in self.kit.jobs:
                if abs(at - arc.at) > 0.02:
                    arc.glide(at)
                elif abs(at - arc.at) > 0.0005:
                    arc.move(at)
            facts = []
            if status["battery"] is not None and not status["on_ac"]:
                floor = status["config"]["end_floor"]
                facts.append(f"Battery {status['battery']}%" + (f", session ends below {floor}%" if floor else ""))
            if status["low_power"]:
                facts.append("Low power mode is on")
            foot = " \u00b7 ".join(facts)
        else:
            marks, longest = self._marks(), timing.format_remaining(status["config"]["max_duration"])
            if self.picked == timing.NO_LIMIT:
                caption = "Awake until you end it"
            else:
                caption = f"Awake until {timing.format_end(now + self.picked, now)}" if self.picked else f"From 1m to {longest}, or no limit"
            texts = {arc.caption: caption, arc.left: timing.format_remaining(marks[0]), arc.right: "No limit"}
            foot = ""
            arc.canvas.itemconfigure(arc.caption, fill=w.SOFT if self.picked else w.ALERT)
        for item, text in texts.items():
            if arc.canvas.itemcget(item, "text") != text:
                arc.canvas.itemconfigure(item, text=text)
        notes = status["warnings"] + [f"Waiting to undo: {p}" for p in status["pending"]]
        for label, text in ((self.foot, foot), (self.notes, "\n".join(notes))):
            if label["text"] != text:
                label.configure(text=text)
                self._fit()

    def _fit(self) -> None:
        """Long warnings make the window taller rather than push buttons out."""
        px = self.kit.px
        self.root.update_idletasks()
        needed = px(52) + self.body.winfo_reqheight() if self.view == "Session" else 0
        self.root.geometry(f"{px(WIDTH)}x{max(px(HEIGHT), needed)}")

    # Activity

    def _activity(self) -> None:
        self.newest = (self.status["latest"] or {}).get("id")
        self._ask_activity()

    def _ask_activity(self) -> None:
        self.newest = (self.status["latest"] or {}).get("id")
        self.send({"cmd": "activity", "read": True})

    def _list(self, items: "list[dict]") -> None:
        px, kit = self.kit.px, self.kit
        for child in self.body.winfo_children():
            child.destroy()
        if not items:
            self._label(self.body, "Nothing here yet").pack(padx=px(PAD), pady=(px(PAD), px(4)), anchor="w")
            self._label(self.body, "Reminders, session ends and problems will be listed here", w.SOFT).pack(padx=px(PAD), anchor="w")
            return
        scroll = w.Scroll(kit, self.body, px(PAD))
        scroll.pack(fill="both", expand=True)
        now, day = time.time(), None
        for item in reversed(items):
            name = day_name(item["time"], now)
            if name != day:
                head = tk.Frame(scroll.inside, bg=w.BACK, height=px(32))
                head.pack(fill="x", pady=(px(16) if day is None else px(24), px(4)))
                head.pack_propagate(False)
                self._label(head, name, w.MUTED, kit.small).pack(side="left")
                if day is None:
                    w.Button(kit, head, "Clear", lambda: self.send({"cmd": "activity-clear"}), "quiet", 56, 32).pack(side="right")
                day = name
            row = tk.Frame(scroll.inside, bg=w.BACK)
            row.pack(fill="x", pady=(0, px(16)))
            row.columnconfigure(1, weight=1)
            color = w.ALERT if item["kind"] == "problem" else "#4A4A50" if item["read"] else w.SUN
            image = kit.shape(px(8), px(8), px(4), color)
            dot = tk.Label(row, image=image, bg=w.BACK, bd=0)
            dot.image = image
            dot.grid(row=0, column=0, padx=(0, px(12)))
            self._label(row, item["title"], font=kit.strong, width=240).grid(row=0, column=1, sticky="w")
            self._label(row, time.strftime("%H:%M", time.localtime(item["time"])), w.MUTED, kit.small).grid(row=0, column=2, sticky="e")
            self._label(row, item["body"], w.SOFT, width=300).grid(row=1, column=1, columnspan=2, sticky="w", pady=(px(2), 0))

    # Settings

    def _settings(self) -> None:
        px, config = self.kit.px, self.status["config"]
        self.scroll = w.Scroll(self.kit, self.body, px(PAD))
        self.scroll.pack(fill="both", expand=True)
        self._group("General")
        self._switch("Start AoA at sign-in", lambda: self.status["autostart"], lambda on: self.send({"cmd": "autostart", "on": on}))
        self._setting("keep_screen_on", "Keep the screen on and unlocked")
        self._lengths("default_duration", "Default session", lambda c: stops(c["max_duration"], *c["presets"]))
        self._lengths("max_duration", "Longest session", lambda _c: [int(s) for s in STOPS if s >= HOUR])
        self._names("presets", "Times in the tray menu", lambda v: ", ".join(map(timing.format_remaining, v)), timing.parse_duration)
        self._group("When the lid closes")
        self._setting("mute_on_lid_close", "Mute audio")
        self._setting("lock_on_lid_close", "Lock the screen")
        self._setting("low_power_on_lid_close", "Turn on low power mode")
        self._names("freeze_list", "Freeze these apps", ", ".join, str)
        self._group("On battery")
        for key, text in (("low_power_floor", "Low power mode below"), ("end_floor", "End the session below")):
            self._stepper(key, text, lambda _c: range(0, 100, 5), lambda v: f"{v}%" if v else "Never")
        self._group("When it gets hot", "" if self.status["heat_reported"] else "This computer does not report its temperature, so these have no effect here.")
        self._setting("thermal_rules", "Act on heat")
        self._setting("thermal_hold", "Keep low power mode until cool")
        for key, text in (("thermal_serious", "Low power mode at"), ("thermal_critical", "End the session at")):
            self._stepper(key, text, lambda _c: range(60, 116, 5), lambda v: f"{v} \u00b0C")
        self._group("Notifications", "Activity lists everything, also what is off here.")
        self._setting("notify_session", "Reminders and session ends")
        self._setting("notify_power", "Battery and low power mode")
        self._setting("notify_problems", "Problems")
        self._setting("notify_sound", "Play a sound")
        self._stepper("remind_before", "Remind me before the end", lambda _c: REMINDERS, lambda v: timing.format_remaining(v) if v else "Never")
        w.Button(self.kit, self.scroll.inside, "Send a test", lambda: self.send({"cmd": "notify-test"})).pack(fill="x", pady=(px(12), px(24)))
        self._label(self.scroll.inside, f"AoA {__version__}", w.MUTED, self.kit.small).pack(anchor="w", pady=(0, px(24)))

    def _group(self, title: str, note: str = "") -> None:
        px = self.kit.px
        first = not self.scroll.inside.winfo_children()
        self._label(self.scroll.inside, title, w.MUTED, self.kit.small).pack(anchor="w", pady=(px(20 if first else 32), px(4)))
        if note:
            self._label(self.scroll.inside, note, w.SOFT, self.kit.small).pack(anchor="w", pady=(px(2), px(4)))

    def _row(self, text: str):
        row = tk.Frame(self.scroll.inside, bg=w.BACK, height=self.kit.px(44))
        row.pack(fill="x")
        row.pack_propagate(False)
        label = self._label(row, text)
        label.pack(side="left")
        return row, label

    def _add(self, control, sync) -> None:
        control.bind("<FocusIn>", lambda _event: self.scroll.show(control) if self.kit.keyboard else None, add="+")
        self.syncs.append(sync)

    def _switch(self, text: str, read, changed) -> None:
        row, label = self._row(text)
        switch = w.Switch(self.kit, row, read(), changed)
        switch.pack(side="right")
        for widget in (row, label):  # The whole row is the target.
            widget.configure(cursor="hand2")
            widget.bind("<ButtonRelease-1>", lambda _event: switch.flip())
        self._add(switch, lambda: switch.sync(read()))

    def _setting(self, key: str, text: str) -> None:
        self._switch(text, lambda: self.status["config"][key], lambda on: self._edit(key, on, 0))

    def _stepper(self, key: str, text: str, values, name) -> None:
        def choices():
            config = self.status["config"]
            return [(name(v), v) for v in sorted({*values(config), config[key]})]

        row, _label = self._row(text)
        stepper = w.Stepper(self.kit, row, choices(), self.status["config"][key], lambda value: self._edit(key, value, SEND_AFTER))
        stepper.pack(side="right")
        self._add(stepper, lambda: stepper.sync(choices(), self.status["config"][key]))

    def _lengths(self, key: str, text: str, values) -> None:
        self._stepper(key, text, values, timing.format_remaining)

    def _names(self, key: str, title: str, show, parse) -> None:
        """A list, typed with commas."""
        px = self.kit.px

        def changed(text: str) -> None:
            try:
                values = [parse(part.strip()) for part in text.split(",") if part.strip()]
            except ValueError as error:
                self.say(str(error))
                return
            self._edit(key, values, 0)

        self._label(self.scroll.inside, title).pack(anchor="w", pady=(px(12), px(8)))
        field = w.Field(self.kit, self.scroll.inside, show(self.status["config"][key]), changed)
        field.pack(fill="x", pady=(0, px(8)))
        self.fields.append(field)
        self._add(field.entry, lambda: field.sync(show(self.status["config"][key])))

    def _edit(self, key: str, value, wait: int) -> None:
        if key in self.edits:
            self.root.after_cancel(self.edits[key][1])
        self.edits[key] = value, self.root.after(wait, self._send_edit, key)

    def _send_edit(self, key: str) -> None:
        value, job = self.edits.pop(key)
        self.root.after_cancel(job)
        self.send({"cmd": "set", "name": key, "value": value})


class Tabs:
    def __init__(self, panel):
        self.panel, self.kit, px = panel, panel.kit, panel.kit.px
        self.canvas = tk.Canvas(panel.root, height=px(52), width=px(WIDTH), bg=w.BACK, highlightthickness=0, bd=0, takefocus=1)
        self.items, self.current, self.over, self.focused, x = {}, "", "", False, px(PAD)
        for name in TABS:
            item = self.canvas.create_text(x, px(26), text=name, font=self.kit.body, fill=w.MUTED, anchor="w")
            left, _top, right, _bottom = self.canvas.bbox(item)
            self.items[name] = item, left + 1, right - 1
            x = right + px(24)
        self.canvas.create_rectangle(0, px(51), px(WIDTH), px(52), fill=w.LINE, outline="")
        self.line = self.canvas.create_rectangle(0, 0, 0, 0, fill=w.TEXT, outline="", state="hidden")
        self.dot_image = self.kit.shape(px(6), px(6), px(3), w.SUN)
        self.dot = self.canvas.create_image(self.items["Activity"][2] + px(8), px(20), image=self.dot_image, state="hidden")
        self.canvas.bind("<Motion>", self._move)
        self.canvas.bind("<Leave>", self._move)
        self.canvas.bind("<ButtonRelease-1>", lambda _event: self.over and self.panel.show(self.over))
        self.canvas.bind("<Left>", lambda _event: self._step(-1))
        self.canvas.bind("<Right>", lambda _event: self._step(1))
        self.canvas.bind("<FocusIn>", lambda _event: self._focus(self.kit.keyboard))
        self.canvas.bind("<FocusOut>", lambda _event: self._focus(False))

    def _color(self) -> None:
        for name, (item, _left, _right) in self.items.items():
            self.canvas.itemconfigure(item, fill=w.TEXT if name == self.current else w.SOFT if name == self.over else w.MUTED)
        self.canvas.itemconfigure(self.line, fill=w.SUN if self.focused else w.TEXT)

    def _focus(self, on: bool) -> None:
        self.focused = on
        self._color()

    def _move(self, event) -> None:
        room = self.kit.px(12)
        inside = 0 <= event.y < self.canvas.winfo_height()
        self.over = next((n for n, (_item, left, right) in self.items.items() if inside and left - room <= event.x < right + room), "")
        self.canvas.configure(cursor="hand2" if self.over else "")
        self._color()

    def _step(self, by: int) -> None:
        if self.current:
            self.panel.show(TABS[(TABS.index(self.current) + by) % len(TABS)])

    def mark(self, unread: bool) -> None:
        self.canvas.itemconfigure(self.dot, state="normal" if unread else "hidden")

    def select(self, name: str) -> None:
        px, first = self.kit.px, not self.current
        self.current = name
        self._color()
        _item, *goal = self.items[name]
        old = self.canvas.coords(self.line)
        start = goal if first else [old[0], old[2]]

        def step(t):
            left, right = (a + (b - a) * t for a, b in zip(start, goal))
            self.canvas.coords(self.line, left, px(50), right, px(52))

        self.canvas.itemconfigure(self.line, state="normal")
        self.kit.animate("tabs", w.FAST + 80, step)


def main(paths) -> int:
    if tk is None:
        print("aoa: the window needs Tk (on Debian and Ubuntu: sudo apt install python3-tk)", file=sys.stderr)
        return 1
    try:
        open_window(paths)[0].mainloop()
    except tk.TclError as error:
        print(f"aoa: no window: {error}", file=sys.stderr)
        return 1
    return 0


def open_window(paths):
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        # A taskbar button of its own, rather than one shared with Python.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("AoA.Panel")
    root = tk.Tk(className="aoa")
    root.withdraw()
    root.iconphoto(True, *(tk.PhotoImage(master=root, data=w.png(s, s, artwork.rgba(s, True))) for s in (64, 32, 16)))
    panel = Panel(root, paths)
    root.update_idletasks()
    if sys.platform == "win32":
        _dark_title_bar(root)
    root.deiconify()
    root.focus_force()
    return root, panel


def _dark_title_bar(root) -> None:
    import ctypes

    frame = ctypes.windll.user32.GetParent(ctypes.c_void_p(root.winfo_id()))
    on, color = ctypes.c_int(1), ctypes.c_int(int.from_bytes(bytes.fromhex(w.BACK[1:]), "little"))
    for attribute, value in ((20, on), (35, color)):  # Dark mode; the caption color on Windows 11.
        ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(frame), attribute, ctypes.byref(value), 4)
