"""Sign-list sessions: parse the researcher's .txt list and track per-sign progress.

Session folder layout:
    <root>/<participant>_<YYYYmmdd_HHMMSS>/
        signs.txt  progress.json
        001_<sign>/     accepted take
        _pending/       take awaiting Accept / Discard
        _discarded/     discarded takes and takes replaced by a re-record
"""

from __future__ import annotations

import json
import re
import shutil
import unicodedata
from datetime import datetime
from pathlib import Path

from .media import find_media, index_media

PROGRESS_FILE = "progress.json"
PENDING_DIR = "_pending"
DISCARDED_DIR = "_discarded"

_UNSAFE = re.compile(r'[/\\:*?"<>|\x00-\x1f\x7f]+')
_SPACES = re.compile(r"\s+")


def safe_filename(name: str, max_len: int = 80) -> str:
    """Filesystem-safe name that keeps Unicode letters (Greek, accents, ...)."""
    s = unicodedata.normalize("NFC", name)
    s = _UNSAFE.sub("_", s)
    s = _SPACES.sub("_", s.strip())
    s = re.sub(r"_+", "_", s).strip("._")
    return s[:max_len].rstrip("._") or "sign"


def _read_text(path: Path) -> tuple[str, str]:
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "cp1253", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", "replace"), "latin-1"


def gloss_key(name: str) -> str:
    """Search key: case- and accent-insensitive (ΣΠΊΤΙ matches σπιτι). Used by the list filter."""
    d = unicodedata.normalize("NFD", name.strip())
    return "".join(c for c in d if unicodedata.category(c) != "Mn").casefold()


def parse_sign_file(path: Path) -> tuple[list[str], list[str]]:
    """One sign per line; blank lines and '#' comments ignored; duplicates get _2, _3."""
    warnings = []
    text, enc = _read_text(path)
    if enc != "utf-8-sig":
        warnings.append(f"File is not UTF-8; read it as {enc}. Check that the sign names look right.")
    signs = []
    for _, name, renamed_from in _parse_lines(text.splitlines()):
        if renamed_from:
            warnings.append(f"Duplicate sign '{renamed_from}' renamed to '{name}'.")
        signs.append(name)
    return signs, warnings


def _parse_lines(lines: list[str]):
    """Yield (line index, gloss name, original name if renamed as a duplicate)."""
    seen = {}
    for k, line in enumerate(lines):
        s = unicodedata.normalize("NFC", line.strip())
        if not s or s.startswith("#"):
            continue
        key = s.casefold()
        if key in seen:
            seen[key] += 1
            yield k, f"{s}_{seen[key]}", s
        else:
            seen[key] = 1
            yield k, s, None


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    k = 2
    while path.with_name(f"{path.name}_{k}").exists():
        k += 1
    return path.with_name(f"{path.name}_{k}")


class SignSession:
    """Progress of one participant through one sign list (persisted in progress.json)."""

    def __init__(self, directory: Path, data: dict):
        self.dir = Path(directory)
        self.data = data
        self._media: dict[str, Path] = {}
        self.rescan_media()

    # ---- construction -----------------------------------------------------
    @classmethod
    def create(cls, root: Path, participant: str, list_path: Path) -> tuple["SignSession", list[str]]:
        signs, warnings = parse_sign_file(list_path)
        if not signs:
            raise ValueError("The list contains no signs.")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        pid = safe_filename(participant) if participant.strip() else "session"
        d = _unique(Path(root) / f"{pid}_{stamp}")
        d.mkdir(parents=True)
        shutil.copyfile(list_path, d / "signs.txt")
        width = max(3, len(str(len(signs))))
        data = {
            "version": 1,
            "participant": participant.strip(),
            "created": datetime.now().isoformat(timespec="seconds"),
            "list_source": str(list_path),
            # reference pictures/videos: a "media" folder next to the list is picked up automatically
            "media_dir": str(Path(list_path).parent / "media") if (Path(list_path).parent / "media").is_dir()
            else None,
            "current": 0,
            "signs": [{"name": s, "folder": f"{i + 1:0{width}d}_{safe_filename(s)}",
                       "status": "pending", "attempts": 0, "accepted_at": None}
                      for i, s in enumerate(signs)],
        }
        sess = cls(d, data)
        sess.save()
        return sess, warnings

    @classmethod
    def open(cls, directory: Path) -> "SignSession":
        d = Path(directory)
        data = json.loads((d / PROGRESS_FILE).read_text(encoding="utf-8"))
        sess = cls(d, data)
        if sess.status(sess.current) == "accepted":
            nxt = sess.next_pending(sess.current)
            if nxt is not None:
                sess.data["current"] = nxt
        return sess

    def save(self):
        tmp = self.dir / (PROGRESS_FILE + ".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.dir / PROGRESS_FILE)

    # ---- queries ----------------------------------------------------------
    @property
    def participant(self) -> str:
        return self.data.get("participant", "")

    @property
    def signs(self) -> list[str]:
        return [s["name"] for s in self.data["signs"]]

    def __len__(self):
        return len(self.data["signs"])

    @property
    def current(self) -> int:
        return int(self.data["current"])

    @current.setter
    def current(self, i: int):
        self.data["current"] = int(i)
        self.save()

    def status(self, i: int) -> str:
        return self.data["signs"][i]["status"]

    def folder(self, i: int) -> str:
        return self.data["signs"][i]["folder"]

    def name(self, i: int) -> str:
        return self.data["signs"][i]["name"]

    def file_tag(self, i: int) -> str:
        """Sign name as used inside file names."""
        return safe_filename(self.name(i))

    @property
    def n_accepted(self) -> int:
        return sum(1 for s in self.data["signs"] if s["status"] == "accepted")

    @property
    def complete(self) -> bool:
        return self.n_accepted == len(self)

    @property
    def progress_text(self) -> str:
        return f"{self.n_accepted} / {len(self)} recorded"

    def next_pending(self, from_idx: int) -> int | None:
        n = len(self)
        for k in range(1, n + 1):
            i = (from_idx + k) % n
            if self.status(i) != "accepted":
                return i
        return None

    # ---- take handling ----------------------------------------------------
    # ---- reference media ------------------------------------------------------
    @property
    def media_dir(self) -> Path | None:
        d = self.data.get("media_dir")
        return Path(d) if d else None

    def set_media_dir(self, folder: Path | None):
        self.data["media_dir"] = str(folder) if folder else None
        self.save()
        self.rescan_media()

    def rescan_media(self):
        self._media = index_media(self.media_dir)

    def media_for(self, i: int) -> Path | None:
        return find_media(self._media, self.name(i)) if self._media else None

    @property
    def n_with_media(self) -> int:
        return sum(1 for i in range(len(self)) if self.media_for(i) is not None)

    # ---- editing the list ---------------------------------------------------
    def find(self, name: str) -> int | None:
        """Index of a gloss, ignoring case only (accents can distinguish glosses)."""
        key = unicodedata.normalize("NFC", name.strip()).casefold()
        return next((i for i, s in enumerate(self.data["signs"])
                     if unicodedata.normalize("NFC", s["name"]).casefold() == key), None)

    def suggest_name(self, name: str) -> str:
        """First free variant: HOUSE -> HOUSE_2 -> HOUSE_3 …"""
        base = re.sub(r"_\d+$", "", name.strip())
        k = 2
        while self.find(f"{base}_{k}") is not None:
            k += 1
        return f"{base}_{k}"

    def _new_entry(self, name: str, added: bool) -> dict:
        nums = [int(m.group(1)) for s in self.data["signs"] if (m := re.match(r"(\d+)_", s["folder"]))]
        width = len(self.data["signs"][0]["folder"].split("_")[0]) if self.data["signs"] else 3
        # numbers are never reused, even if a hand-added gloss was removed again
        num = max(max(nums, default=0), self.data.get("last_number", 0)) + 1
        self.data["last_number"] = num
        entry = {"name": name, "folder": f"{num:0{width}d}_{safe_filename(name)}",
                 "status": "pending", "attempts": 0, "accepted_at": None}
        if added:
            entry.update({"added": True, "added_at": datetime.now().isoformat(timespec="seconds")})
        return entry

    def _signs_txt_lines(self) -> list[str]:
        p = self.dir / "signs.txt"
        return _read_text(p)[0].splitlines() if p.exists() else []

    def _write_signs_txt(self, lines: list[str]):
        tmp = self.dir / "signs.txt.tmp"
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")   # always rewritten as UTF-8
        tmp.replace(self.dir / "signs.txt")

    @staticmethod
    def _drop_line(lines: list[str], name: str) -> bool:
        """Remove the signs.txt line that parses to `name` (duplicates are renamed _2, _3 by the parser)."""
        for k, parsed, _ in _parse_lines(lines):
            if parsed == name:
                del lines[k]
                return True
        return False

    def last_recorded(self) -> int | None:
        """Index of the most recently accepted sign."""
        folder = self.data.get("last_accepted")
        idx = next((i for i, s in enumerate(self.data["signs"])
                    if s["folder"] == folder and s["status"] == "accepted"), None)
        if idx is None:   # e.g. older sessions, or that take was deleted: use the latest timestamp
            done = [(s["accepted_at"] or "", i) for i, s in enumerate(self.data["signs"]) if s["status"] == "accepted"]
            idx = max(done)[1] if done else None
        return idx

    def add_sign(self, name: str, after: int | None = None) -> int:
        """Insert a new gloss and make it current. By default it goes right after the most recently
        recorded sign (or at the current position if nothing is recorded yet).
        Existing folder numbers never change; the new one gets the next free number."""
        name = unicodedata.normalize("NFC", name.strip())
        if not name or name.startswith("#"):
            raise ValueError("Type a gloss first.")
        if self.find(name) is not None:
            raise ValueError(f"'{name}' is already in the list.")
        if after is None:
            last = self.last_recorded()
            pos = last + 1 if last is not None else self.current
        else:
            pos = after + 1
        self.data["signs"].insert(pos, self._new_entry(name, added=True))
        self.data["current"] = pos
        self._write_signs_txt(self._signs_txt_lines() + [name])
        self.save()
        return pos

    def delete_sign(self, i: int) -> Path | None:
        """Remove a gloss from the list and signs.txt. A recorded take is moved to _discarded (returned)."""
        if len(self) <= 1:
            raise ValueError("The list must keep at least one gloss — use Clear list to end the session.")
        s = self.data["signs"][i]
        moved = None
        take = self.dir / s["folder"]
        if take.is_dir():
            moved = self._to_discarded(take, f"{s['folder']}_deleted_{datetime.now():%H%M%S}")
        lines = self._signs_txt_lines()
        if self._drop_line(lines, s["name"]):
            self._write_signs_txt(lines)
        del self.data["signs"][i]
        deleted = self.data.setdefault("deleted", [])
        deleted.append({"name": s["name"], "folder": s["folder"], "status": s["status"],
                        "deleted_at": datetime.now().isoformat(timespec="seconds"),
                        "moved_to": str(moved) if moved else None})
        cur = self.current
        if i < cur or cur >= len(self):
            cur -= 1
        self.data["current"] = max(cur, 0)
        if self.status(self.current) == "accepted":
            nxt = self.next_pending(self.current - 1 if self.current else len(self) - 1)
            if nxt is not None:
                self.data["current"] = nxt
        self.save()
        return moved

    def refresh(self) -> dict:
        """Re-sync with the disk after manual changes. Returns what changed:
        unmarked: take folder deleted -> not recorded again   (hand-added glosses are removed instead)
        marked:   folder present but not marked recorded (e.g. restored from _discarded)
        added:    new lines found in signs.txt (appended at the end)"""
        report = {"unmarked": [], "removed": [], "marked": [], "added": []}
        self.rescan_media()
        cur_folder = self.folder(self.current) if len(self) else None
        txt = self._signs_txt_lines()
        keep = []
        for s in self.data["signs"]:
            exists = (self.dir / s["folder"]).is_dir()
            if s["status"] == "accepted" and not exists:
                if s.get("added"):
                    report["removed"].append(s["name"])
                    self._drop_line(txt, s["name"])        # drop its line from signs.txt
                    continue
                s["status"], s["accepted_at"] = "pending", None
                report["unmarked"].append(s["name"])
            elif s["status"] != "accepted" and exists:
                s["status"] = "accepted"
                s["accepted_at"] = s.get("accepted_at") or datetime.now().isoformat(timespec="seconds")
                report["marked"].append(s["name"])
            keep.append(s)
        self.data["signs"] = keep
        if report["removed"]:
            self._write_signs_txt(txt)
        # new lines typed into signs.txt
        if (self.dir / "signs.txt").exists():
            listed, _ = parse_sign_file(self.dir / "signs.txt")
            for name in listed:
                if self.find(name) is None:
                    self.data["signs"].append(self._new_entry(name, added=False))
                    report["added"].append(name)
        # keep the same current sign if it still exists
        idx = next((i for i, s in enumerate(self.data["signs"]) if s["folder"] == cur_folder), None)
        if idx is None:
            idx = min(self.current, len(self) - 1) if len(self) else 0
        self.data["current"] = max(idx, 0)
        if len(self) and self.status(self.current) == "accepted" and report["unmarked"] + report["removed"]:
            nxt = self.next_pending(self.current - 1 if self.current else len(self) - 1)
            if nxt is not None:
                self.data["current"] = nxt
        self.save()
        return report

    def pending_take_dir(self, i: int) -> Path:
        stamp = datetime.now().strftime("%H%M%S")
        return _unique(self.dir / PENDING_DIR / f"{self.folder(i)}_{stamp}")

    def _to_discarded(self, src: Path, name: str) -> Path:
        dst = _unique(self.dir / DISCARDED_DIR / name)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        return dst

    def accept(self, i: int, pending: Path) -> Path:
        """Move the pending take into place; an older accepted take goes to _discarded."""
        final = self.dir / self.folder(i)
        if final.exists():
            self._to_discarded(final, f"{self.folder(i)}_replaced_{datetime.now():%H%M%S}")
        Path(pending).rename(final)
        s = self.data["signs"][i]
        s["status"] = "accepted"
        s["attempts"] += 1
        s["accepted_at"] = datetime.now().isoformat(timespec="seconds")
        self.data["last_accepted"] = s["folder"]
        self.save()
        return final

    def discard(self, i: int, pending: Path) -> Path | None:
        self.data["signs"][i]["attempts"] += 1
        self.save()
        if Path(pending).exists():
            return self._to_discarded(Path(pending), Path(pending).name)
        return None

    def cleanup_stale_pending(self) -> list[Path]:
        """Takes left undecided by a crash/quit are moved to _discarded."""
        moved = []
        p = self.dir / PENDING_DIR
        if p.exists():
            for d in sorted(p.iterdir()):
                if d.is_dir():
                    moved.append(self._to_discarded(d, d.name))
        return moved
