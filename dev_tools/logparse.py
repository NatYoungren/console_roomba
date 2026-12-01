"""Load a console_roomba game log (JSONL, see console_roomba/gamelog.py) into a tolerant structure.

Stdlib only. Never raises on malformed lines: they are skipped and reported in `Log.warnings`.
"""

import glob
import json
import os
from dataclasses import dataclass, field

SUPPORTED_LOG_VERSIONS = (1,)
ITEMS = ("roomba", "speed", "power")


@dataclass
class Log:
    path: str
    events: list = field(default_factory=list)
    start: dict = field(default_factory=dict)
    end: dict = None                      # None when the session crashed / is still running
    snapshots: list = field(default_factory=list)
    purchases: list = field(default_factory=list)
    advances: list = field(default_factory=list)
    new_rooms: list = field(default_factory=list)
    thresholds: list = field(default_factory=list)
    debug_cash: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    @property
    def config(self):
        return self.start.get("config", {})

    @property
    def stem(self):
        return os.path.splitext(os.path.basename(self.path))[0]


def load_log(path):
    log = Log(path=path)
    bad = 0
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                bad += 1
                continue
            if isinstance(rec, dict) and "event" in rec:
                log.events.append(rec)
    if bad:
        log.warnings.append(f"{bad} malformed line(s) skipped (truncated write?)")

    by_event = {
        "snapshot": log.snapshots, "purchase": log.purchases, "room_advance": log.advances,
        "room_new": log.new_rooms, "threshold_reached": log.thresholds,
        "debug_cash": log.debug_cash,
    }
    for rec in log.events:
        name = rec["event"]
        if name == "session_start" and not log.start:
            log.start = rec
        elif name == "session_end":
            log.end = rec
        elif name in by_event:
            by_event[name].append(rec)

    if not log.start:
        log.warnings.append("no session_start record; config-derived metrics unavailable")
    elif log.start.get("log_version") not in SUPPORTED_LOG_VERSIONS:
        log.warnings.append(f"log_version {log.start.get('log_version')!r} not in "
                            f"{SUPPORTED_LOG_VERSIONS}; field meanings may differ")
    if log.end is None:
        log.warnings.append("no session_end record; last snapshot is treated as the end")
    if log.start.get("offline"):
        log.warnings.append("session started with offline progress; first stint includes it")
    if log.start.get("debug_flag") or any(e.get("debug_used") for e in log.events):
        log.warnings.append("debug mode/keys were active: sim speed and economy may be altered")
    if log.debug_cash:
        log.warnings.append(f"{len(log.debug_cash)} debug_cash event(s); levels/upgrades after "
                            "them are affected (debug money is excluded from lifetime_earned)")
    if any(r.get("cause") == "debug" for r in log.new_rooms):
        log.warnings.append("debug room jump(s) present; affected stints are flagged")
    if len(log.snapshots) < 2:
        log.warnings.append("fewer than 2 snapshots; most derived metrics will be empty")
    return log


def find_logs(target, include_all=False):
    """Resolve a file/directory argument to a list of log paths (newest last)."""
    if os.path.isfile(target):
        return [target]
    paths = sorted(glob.glob(os.path.join(target, "*session_*.jsonl")))
    return paths if include_all else paths[-1:]
