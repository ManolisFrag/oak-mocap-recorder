"""Human-readable session log (<participant>_session_log.txt) in the session folder.

A section is appended whenever a session ends or pauses (list cleared, another session
loaded, all signs recorded, app closed); resuming later adds a new section.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .signlist import SignSession, safe_filename


def log_path(sess: SignSession) -> Path:
    return sess.dir / f"{safe_filename(sess.participant or 'session')}_session_log.txt"


def _take_info(take_dir: Path) -> dict:
    try:
        tj = json.loads((take_dir / "take.json").read_text(encoding="utf-8"))
    except Exception:
        return {}
    dropped = 0
    for cam in (tj.get("cameras") or {}).values():
        dropped += sum((cam.get("frames_dropped") or {}).values())
    return {"duration": tj.get("duration_s"), "dropped": dropped, "gaps": len(tj.get("gaps") or {})}


def write_section(sess: SignSession, started: datetime, reason: str, app_version: str,
                  settings: dict, cameras: list[dict], events: list[tuple[datetime, str, str]]) -> Path:
    path = log_path(sess)
    now = datetime.now()
    L = []
    L.append("=" * 78)
    L.append(f"OAK Mocap Recorder {app_version} — session log")
    L.append(f"Participant : {sess.participant or '(none)'}")
    L.append(f"Session     : {sess.dir}")
    L.append(f"Sign list   : {sess.data.get('list_source', '')}")
    L.append(f"Media folder: {sess.media_dir or '(none)'}")
    L.append(f"This part   : {started:%Y-%m-%d %H:%M:%S} → {now:%Y-%m-%d %H:%M:%S}   ({reason})")
    L.append(f"Progress    : {sess.progress_text}")
    L.append("")
    L.append("Settings: " + ", ".join(f"{k}={settings[k]}" for k in
                                      ("rgb_resolution", "fps", "codec", "mono_resolution", "depth_preset",
                                       "anti_banding") if k in settings)
             + "; streams=" + "+".join(k for k, v in (settings.get("streams") or {}).items() if v))
    L.append("Cameras : " + ("; ".join(f"{c['name']} ({c['id']}, {c.get('product', '?')}, USB {c.get('usb', '?')})"
                                       for c in cameras) or "(none connected)"))
    L.append("")
    L.append(f"{'#':>4}  {'gloss':<28} {'status':<12} {'takes':>5}  {'recorded at':<19} {'dur s':>6} "
             f"{'dropped':>7}  reference media")
    for i in range(len(sess)):
        e = sess.data["signs"][i]
        info = _take_info(sess.dir / e["folder"]) if e["status"] == "accepted" else {}
        media = sess.media_for(i)
        dur = f"{info['duration']:.1f}" if info.get("duration") is not None else ""
        drop = str(info.get("dropped", "")) if info else ""
        if info.get("gaps"):
            drop += " (disc.)"
        status = "recorded" if e["status"] == "accepted" else "not yet"
        name = e["name"] + (" (+)" if e.get("added") else "")
        L.append(f"{i + 1:>4}  {name:<28} {status:<12} {e.get('attempts', 0):>5}  "
                 f"{(e.get('accepted_at') or '').replace('T', ' '):<19} {dur:>6} {drop:>7}  "
                 f"{media.name if media else ''}")
    L.append("      (+) = gloss added during the session; takes = recorded attempts incl. discarded")
    deleted = sess.data.get("deleted") or []
    if deleted:
        L.append("")
        L.append("Deleted glosses:")
        for d in deleted:
            L.append(f"  {d['deleted_at'].replace('T', ' ')}  {d['name']}"
                     + (f"  (recording moved to {Path(d['moved_to']).name})" if d.get("moved_to") else ""))
    L.append("")
    L.append("Events:")
    for t, level, text in events:
        tag = {"warn": "WARNING ", "error": "ERROR   "}.get(level, "")
        L.append(f"  {t:%H:%M:%S}  {tag}{text}")
    if not events:
        L.append("  (none)")
    L.append("")
    with open(path, "a", encoding="utf-8") as f:
        if path.stat().st_size if path.exists() else 0:
            f.write("\n")
        f.write("\n".join(L))
    return path
