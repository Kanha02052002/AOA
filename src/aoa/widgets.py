"""Drawing and controls for the window. Tk draws no smooth curves of its own,
so shapes are small images made here, with real edges at any display scale."""

from __future__ import annotations

import base64
import struct
import sys
import time
import tkinter as tk
import zlib
from tkinter import font as tkfont

# One neutral ramp. SUN is for "awake" only, never for decoration.
BACK, RAISED, HOVER, LINE = "#141416", "#232326", "#2E2E32", "#2A2A2D"
TEXT, SOFT, MUTED, INK = "#EDEDEE", "#A4A4AA", "#87878E", "#141416"
SUN, ALERT, LIGHT = "#F2A93B", "#E98872", "#D8D8DB"
FAST, SLOW = 140, 420


def mix(a: str, b: str, t: float) -> str:
    pairs = zip(bytes.fromhex(a[1:]), bytes.fromhex(b[1:]))
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in pairs)


def png(width: int, height: int, rgba: bytes) -> str:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\0" + rgba[y * width * 4 : (y + 1) * width * 4] for y in range(height))
    head = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(rows, 1)) + chunk(b"IEND", b"")
    return base64.b64encode(data).decode()


def rounded_pixels(width: int, height: int, radius: int, fill: str, ring: "str | None" = None, edge: int = 1, split: int = 0, front: str = "") -> bytes:
    """A rounded rectangle as RGBA. The first `split` columns use `front`."""
    radius = min(radius, width // 2, height // 2)
    colors = {name: bytes.fromhex(name[1:]) for name in (fill, ring or fill, front or fill)}

    def pixel(x: int, y: int) -> bytes:
        base = colors[front if x < split else fill]
        dx, dy = max(radius - x - 0.5, x + 0.5 - (width - radius), 0), max(radius - y - 0.5, y + 0.5 - (height - radius), 0)
        if dx and dy:
            depth = radius - (dx * dx + dy * dy) ** 0.5
        else:
            depth = min(x, y, width - 1 - x, height - 1 - y) + 0.5
        cover = min(max(depth + 0.5, 0), 1)
        if ring:
            inner = min(max(depth - edge + 0.5, 0), 1)
            base = bytes(round(r + (b - r) * inner) for r, b in zip(colors[ring], base))
        return base + bytes((round(255 * cover),))

    def row(y: int) -> bytes:
        side = max(radius, edge)
        if width <= 2 * side:
            return b"".join(pixel(x, y) for x in range(width))
        left, right = (b"".join(pixel(x, y) for x in part) for part in (range(side), range(width - side, width)))
        cut = min(max(split, side), width - side)
        return left + pixel(side, y) * (cut - side) + pixel(width - side - 1, y) * (width - side - cut) + right

    top = max(radius, edge)
    if height <= 2 * top:
        return b"".join(row(y) for y in range(height))
    return b"".join(row(y) for y in range(top)) + row(top) * (height - 2 * top) + b"".join(row(y) for y in range(height - top, height))


class Kit:
    """Scale, fonts, cached images and motion, shared by every control."""

    def __init__(self, root):
        self.root = root
        self.scale = max(root.winfo_fpixels("1i") / 96, 1)
        self.keyboard = False  # Focus rings show only for keyboard users.
        self.images: dict = {}
        self.jobs: dict = {}
        self.motion = _motion_wanted()
        names = set(tkfont.families(root))
        plain = tkfont.nametofont("TkDefaultFont").actual("family")
        text = next((n for n in ("Segoe UI Variable Text", "Segoe UI") if n in names), plain)
        strong = next((n for n in ("Segoe UI Variable Text Semibold", "Segoe UI Semibold") if n in names), None)
        figure = next((n for n in ("Segoe UI Variable Display Semilight", "Segoe UI Variable Display Semil", "Segoe UI Semilight") if n in names), text)
        self.body, self.small = (text, -self.px(14)), (text, -self.px(12))
        self.strong = (strong, -self.px(14)) if strong else (text, -self.px(14), "bold")
        self.figure, self.figure_small = (figure, -self.px(44)), (figure, -self.px(32))
        root.bind_all("<Key>", lambda event: self._used_keyboard(event.keysym), add="+")
        root.bind_all("<ButtonPress>", lambda _event: self._used_mouse(), add="+")

    def _used_keyboard(self, key: str) -> None:
        if key in ("Tab", "ISO_Left_Tab", "Left", "Right", "Up", "Down"):
            self.keyboard = True

    def _used_mouse(self) -> None:
        self.keyboard = False

    def px(self, size: float) -> int:
        return round(size * self.scale)

    def shape(self, width: int, height: int, radius: int, fill: str, ring: "str | None" = None, edge: int = 1, split: int = 0, front: str = ""):
        key = (width, height, radius, fill, ring, edge, split, front)
        if key not in self.images:
            if len(self.images) > 400:  # Animation frames; what is on screen keeps its own reference.
                self.images.clear()
            data = png(width, height, rounded_pixels(width, height, radius, fill, ring, edge, split, front))
            self.images[key] = tk.PhotoImage(master=self.root, data=data)
        return self.images[key]

    def animate(self, key, duration: int, step) -> None:
        """Call `step` with 0..1, easing out. A new run under a key replaces the old."""
        self.stop(key)
        if not self.motion:
            step(1.0)
            return
        begun = time.monotonic()

        def frame():
            done = min((time.monotonic() - begun) * 1000 / duration, 1)
            if done < 1:
                self.jobs[key] = self.root.after(12, frame)
            else:
                self.jobs.pop(key, None)
            step(1 - (1 - done) ** 3)

        frame()

    def stop(self, key) -> None:
        job = self.jobs.pop(key, None)
        if job:
            self.root.after_cancel(job)


def _motion_wanted() -> bool:
    if sys.platform != "win32":
        return True
    import ctypes

    value = ctypes.c_int(1)
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(value), 0)  # SPI_GETCLIENTAREAANIMATION
    return bool(value.value)


class Control(tk.Canvas):
    """A canvas that is one control: hover, press, focus and keys."""

    def __init__(self, kit: Kit, parent, width: int, height: int):
        super().__init__(parent, width=kit.px(width), height=kit.px(height), bg=BACK, highlightthickness=0, bd=0, takefocus=1, cursor="hand2")
        self.kit, self.heat, self.focused, self.pressed = kit, 0.0, False, False
        self.wide, self.high = kit.px(width), kit.px(height)
        self.bind("<Configure>", self._resized)
        self.bind("<Enter>", lambda _event: self._warm(1))
        self.bind("<Leave>", lambda _event: self._warm(0))
        self.bind("<FocusIn>", lambda _event: self._focus(True))
        self.bind("<FocusOut>", lambda _event: self._focus(False))
        self.bind("<Destroy>", lambda _event: kit.stop(self))

    def _resized(self, event) -> None:
        if (event.width, event.height) != (self.wide, self.high):
            self.wide, self.high = event.width, event.height
            self.draw()

    def _warm(self, target: float) -> None:
        start = self.heat

        def step(t):
            self.heat = start + (target - start) * t
            self.draw()

        self.kit.animate(self, FAST, step)

    def _focus(self, on: bool) -> None:
        self.focused = on and self.kit.keyboard
        self.draw()

    def picture(self, x: float, y: float, image, anchor: str = "nw") -> None:
        self.create_image(x, y, image=image, anchor=anchor)
        self.kept.append(image)

    def draw(self) -> None:
        self.delete("all")
        self.kept: list = []
        self.paint()

    def paint(self) -> None:
        raise NotImplementedError


class Button(Control):
    LOOKS = {"main": (TEXT, "#FFFFFF", INK), "plain": (RAISED, HOVER, TEXT), "quiet": (BACK, RAISED, SOFT)}

    def __init__(self, kit, parent, text: str, action, look: str = "plain", width: int = 80, height: int = 40):
        super().__init__(kit, parent, width, height)
        self.text, self.action, self.look = text, action, look
        self.bind("<ButtonPress-1>", lambda _event: self._press(True))
        self.bind("<ButtonRelease-1>", self._release)
        for key in ("<Return>", "<space>"):
            self.bind(key, lambda _event: self.action())
        self.draw()

    def _press(self, on: bool) -> None:
        self.pressed = on
        self.draw()

    def _release(self, event) -> None:
        inside = 0 <= event.x < self.wide and 0 <= event.y < self.high
        self._press(False)
        if inside:
            self.action()

    def paint(self) -> None:
        cold, warm, ink = self.LOOKS[self.look]
        fill = mix(cold, warm, self.heat)
        if self.pressed:
            fill = mix(fill, BACK, 0.18)
        kit = self.kit
        self.picture(0, 0, kit.shape(self.wide, self.high, kit.px(9), fill, SUN if self.focused else None, kit.px(2)))
        self.create_text(self.wide / 2, self.high / 2, text=self.text, fill=ink, font=kit.strong if self.look == "main" else kit.body)


class HoldButton(Button):
    """Ends something that matters, so a stray click does nothing."""

    def __init__(self, kit, parent, text: str, action, hold: int = 700):
        self.hold, self.filled = hold, 0.0
        super().__init__(kit, parent, text, action, "plain", height=44)
        self.bind("<Leave>", lambda _event: (self._stop(), self._warm(0)))

    def _press(self, on: bool) -> None:
        self.kit.stop((self, "hold"))
        if on:
            self.begun = time.monotonic()
            self._fill()
        else:
            self._stop()

    def _release(self, _event) -> None:
        self._stop()

    def _stop(self) -> None:
        self.kit.stop((self, "hold"))
        self.filled = 0.0
        self.draw()

    def _fill(self) -> None:
        self.filled = min((time.monotonic() - self.begun) * 1000 / self.hold, 1)
        self.draw()
        if self.filled >= 1:
            self.filled = 0.0
            self.action()
        else:
            self.kit.jobs[(self, "hold")] = self.after(16, self._fill)

    def paint(self) -> None:
        kit = self.kit
        shape = kit.shape(self.wide, self.high, kit.px(9), mix(RAISED, HOVER, self.heat), SUN if self.focused else None, kit.px(2), round(self.filled * self.wide), "#55555B")
        self.picture(0, 0, shape)
        self.create_text(self.wide / 2, self.high / 2, text=self.text, fill=TEXT, font=kit.body)


class Switch(Control):
    def __init__(self, kit, parent, on: bool, changed):
        super().__init__(kit, parent, 40, 24)
        self.on, self.at, self.changed = on, float(on), changed
        self.bind("<ButtonRelease-1>", lambda _event: self.flip())
        for key in ("<Return>", "<space>"):
            self.bind(key, lambda _event: self.flip())
        self.draw()

    def flip(self) -> None:
        self.sync(not self.on)
        self.changed(self.on)

    def sync(self, on: bool) -> None:
        if on == self.on:
            return
        self.on, start = on, self.at

        def step(t):
            self.at = start + (on - start) * t
            self.draw()

        self.kit.animate((self, "flip"), FAST, step)

    def paint(self) -> None:
        px = self.kit.px
        track = mix(mix("#3A3A3F", "#48484E", self.heat), LIGHT, self.at)
        self.picture(0, 0, self.kit.shape(px(40), px(24), px(12), track, SUN if self.focused else None, px(2)))
        knob = self.kit.shape(px(16), px(16), px(8), mix(SOFT, INK, self.at))
        self.picture(px(4) + self.at * px(16), px(4), knob)


class Stepper(Control):
    """One of a list of values, with minus and plus. Holding repeats."""

    def __init__(self, kit, parent, choices: "list[tuple[str, int]]", current: int, changed):
        super().__init__(kit, parent, 136, 32)
        self.choices, self.current, self.changed, self.side = choices, current, changed, 0
        self.bind("<Motion>", self._move)
        self.bind("<ButtonPress-1>", self._down)
        self.bind("<ButtonRelease-1>", lambda _event: kit.stop((self, "repeat")))
        for key, by in (("<Left>", -1), ("<Down>", -1), ("<Right>", 1), ("<Up>", 1), ("<minus>", -1), ("<plus>", 1)):
            self.bind(key, lambda _event, d=by: self.step(d))
        self.draw()

    def index(self) -> int:
        return next(i for i, (_label, value) in enumerate(self.choices) if value == self.current)

    def step(self, by: int) -> bool:
        index = self.index() + by
        if not 0 <= index < len(self.choices):
            return False
        self.current = self.choices[index][1]
        self.draw()
        self.changed(self.current)
        return True

    def sync(self, choices, current: int) -> None:
        if (choices, current) != (self.choices, self.current):
            self.choices, self.current = choices, current
            self.draw()

    def _side(self, x: int) -> int:
        reach = self.kit.px(36)
        return -1 if x < reach else 1 if x >= self.wide - reach else 0

    def _move(self, event) -> None:
        side = self._side(event.x)
        if side != self.side:
            self.side = side
            self.draw()

    def _down(self, event) -> None:
        side = self._side(event.x)

        def again(wait):
            if self.step(side):
                self.kit.jobs[(self, "repeat")] = self.after(wait, again, 80)

        self.kit.stop((self, "repeat"))
        if side:
            again(400)

    def paint(self) -> None:
        kit, px = self.kit, self.kit.px
        self.picture(0, 0, kit.shape(self.wide, self.high, px(8), RAISED, SUN if self.focused else None, px(2)))
        index, middle, arm = self.index(), self.high // 2, px(4)
        for side, x, usable in ((-1, px(18), index > 0), (1, self.wide - px(18), index < len(self.choices) - 1)):
            if usable and side == self.side and self.heat:
                self.picture(x - px(14), middle - px(12), kit.shape(px(28), px(24), px(6), mix(RAISED, "#3A3A3F", self.heat)))
            ink, thick = (TEXT if usable else "#55555B"), max(px(1.5), 1)
            self.create_rectangle(x - arm, middle - thick // 2, x + arm, middle - thick // 2 + thick, fill=ink, outline="")
            if side > 0:
                self.create_rectangle(x - thick // 2, middle - arm, x - thick // 2 + thick, middle + arm, fill=ink, outline="")
        self.create_text(self.wide / 2, self.high / 2, text=self.choices[index][0], fill=TEXT, font=kit.body)


class Field(tk.Canvas):
    """A line of text on a rounded surface. `changed` runs on Enter and on
    leaving the field, once per edit."""

    def __init__(self, kit, parent, text: str, changed):
        super().__init__(parent, height=kit.px(40), width=kit.px(80), bg=BACK, highlightthickness=0, bd=0)
        self.kit, self.last, self.changed = kit, text, changed
        self.entry = tk.Entry(self, font=kit.body, bg=RAISED, fg=TEXT, insertbackground=TEXT, relief="flat", bd=0, highlightthickness=0)
        self.entry.configure(selectbackground="#4A4A50", selectforeground=TEXT)
        self.entry.insert(0, text)
        self.entry.bind("<Return>", lambda _event: self.save())
        self.entry.bind("<FocusOut>", lambda _event: (self.save(), self.draw(False)))
        self.entry.bind("<FocusIn>", lambda _event: self.draw(True))
        self.bind("<Configure>", lambda _event: self.draw(self.focus_get() is self.entry))
        self.bind("<ButtonPress-1>", lambda _event: self.entry.focus_set())

    def draw(self, focused: bool) -> None:
        px, wide, high = self.kit.px, self.winfo_width(), self.winfo_height()
        self.delete("all")
        self.image = self.kit.shape(wide, high, px(9), RAISED, "#6B6B72" if focused else None)
        self.create_image(0, 0, image=self.image, anchor="nw")
        self.create_window(px(12), high // 2, window=self.entry, anchor="w", width=max(wide - px(24), 1))

    def save(self) -> None:
        text = self.entry.get()
        if text != self.last:
            self.last = text
            self.changed(text)

    def sync(self, text: str) -> None:
        if self.focus_get() is not self.entry and text != self.last:
            self.entry.delete(0, "end")
            self.entry.insert(0, text)
            self.last = text


class Scroll(tk.Frame):
    """Content taller than the window. Put children in `inside`."""

    def __init__(self, kit, parent, gutter: int):
        super().__init__(parent, bg=BACK)
        self.kit, self.top, self.gutter = kit, 0.0, gutter
        self.canvas = tk.Canvas(self, bg=BACK, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.inside = tk.Frame(self.canvas, bg=BACK)
        self.canvas.create_window(gutter, 0, window=self.inside, anchor="nw", tags="inside")
        self.bar = tk.Frame(self, bg="#3A3A3F", cursor="arrow")
        self.canvas.bind("<Configure>", lambda event: (self.canvas.itemconfigure("inside", width=event.width - 2 * gutter), self._place()))
        self.inside.bind("<Configure>", lambda _event: self._place())
        self.bar.bind("<ButtonPress-1>", self._grab)
        self.bar.bind("<B1-Motion>", self._pull)
        top = self.winfo_toplevel()
        top.bind("<MouseWheel>", lambda event: self.by(-event.delta / 120 * 80))
        top.bind("<Button-4>", lambda _event: self.by(-80))
        top.bind("<Button-5>", lambda _event: self.by(80))
        self.goal = 0.0

    def _span(self) -> "tuple[int, int]":
        return self.inside.winfo_reqheight(), max(self.canvas.winfo_height(), 1)

    def by(self, distance: float) -> None:
        self.to(self.goal + distance * self.kit.scale)

    def to(self, goal: float) -> None:
        if not self.winfo_exists():
            return
        full, seen = self._span()
        self.goal, start = min(max(goal, 0), max(full - seen, 0)), self.top

        def step(t):
            if self.winfo_exists():
                self.top = start + (self.goal - start) * t
                self._place()

        self.kit.animate("scroll", FAST + 60, step)

    def show(self, widget) -> None:
        """Bring a control reached with Tab into view."""
        full, seen = self._span()
        y, room = widget.winfo_rooty() - self.inside.winfo_rooty(), self.kit.px(24)
        if y - room < self.goal:
            self.to(y - 2 * room)
        elif y + widget.winfo_height() + room > self.goal + seen:
            self.to(y + widget.winfo_height() + room - seen)

    def _place(self) -> None:
        full, seen = self._span()
        self.top = min(self.top, max(full - seen, 0))
        self.canvas.coords("inside", self.gutter, -round(self.top))
        if full <= seen:
            self.bar.place_forget()
            return
        size = max(seen * seen // full, self.kit.px(32))
        self.bar.place(relx=1, x=-self.kit.px(8), y=round(self.top / (full - seen) * (seen - size)), width=self.kit.px(4), height=size, anchor="nw")

    def _grab(self, event) -> None:
        self.held = event.y_root, self.top

    def _pull(self, event) -> None:
        full, seen = self._span()
        size = self.bar.winfo_height()
        y, top = self.held
        self.kit.stop("scroll")
        self.top = self.goal = min(max(top + (event.y_root - y) * (full - seen) / max(seen - size, 1), 0), max(full - seen, 0))
        self._place()
