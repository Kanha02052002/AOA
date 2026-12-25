"""What AoA told the user: a short history on disk, so a message missed as a
pop-up can still be read in the window."""

from __future__ import annotations

from pathlib import Path

from .store import read_json, write_json

KEEP = 50
# Kind: the setting that turns its pop-ups off. History is kept either way.
KINDS = {"session": "notify_session", "power": "notify_power", "problem": "notify_problems"}


class Notices:
    def __init__(self, path: Path, log):
        self.path, self.log = path, log
        self.items: "list[dict]" = []
        self.load()

    def load(self) -> None:
        try:
            raw = read_json(self.path)
        except (OSError, ValueError) as error:
            self.log(f"the notification history cannot be read, so it starts again: {error}")
            raw = None
        self.items = [i for i in raw if valid(i)][-KEEP:] if isinstance(raw, list) else []

    def add(self, now: float, kind: str, title: str, body: str, read: bool = False) -> dict:
        number = max((i["id"] for i in self.items), default=0) + 1
        item = {"id": number, "time": now, "kind": kind, "title": title, "body": body, "read": read}
        self.items = self.items[1 - KEEP :] + [item]
        self._save()
        return item

    def mark_read(self) -> None:
        if self.unread:
            self.items = [{**i, "read": True} for i in self.items]
            self._save()

    def clear(self) -> None:
        self.items = []
        self._save()

    @property
    def unread(self) -> int:
        return sum(not i["read"] for i in self.items)

    def _save(self) -> None:
        try:
            write_json(self.path, self.items)
        except OSError as error:
            self.log(f"the notification history could not be saved: {error}")


def valid(item) -> bool:
    shape = {"id": int, "time": (int, float), "kind": str, "title": str, "body": str, "read": bool}
    return isinstance(item, dict) and all(isinstance(item.get(key), kind) for key, kind in shape.items())
