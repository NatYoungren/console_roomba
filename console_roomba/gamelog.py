"""Game log for balancing and analysis: one JSON object per line (JSONL), one file per session.

Record kinds (the "event" field):
  session_start  constants/config, settings, initial snapshot, offline-progress report,
                 "sim" (parameters of a scripted simulation run, else null)
  snapshot       full state + cumulative counters + "interval" rates since the previous snapshot
  purchase       a roomba or one roomba's upgrade bought (item = roomba/speed/power, cost; for
                 "roomba": new roomba count + roomba_type; for upgrades: that roomba's new level
                 + its index in the snapshot's "equipment" list)
  sell           a roomba sold (index it had, roomba_type, refund, roombas left)
  room_advance   the grime stayed under the threshold long enough to enter the next room;
                 "summary" describes the room that was just finished
  room_new       a fresh room was generated (cause: advance / debug)
  threshold_reached  grime first dropped under the threshold
  debug_cash     the $ debug key was used (money is excluded from lifetime_earned)
  session_end    final snapshot
Every record also carries wall-clock time, session time, play_time, level_time, room_level,
money and grime_fraction. `debug_used` flags sessions where debug keys changed the economy.
"""

import json
import os
import time
from datetime import datetime

from . import game as G

LOG_VERSION = 1
SNAPSHOT_INTERVAL = 15.0    # game seconds between snapshots


def default_log_dir():
    """`debug/` at the project root (next to the console_roomba package)."""
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "debug")


def _config():
    names = (
        "ROOMBA_W", "ROOMBA_H", "MAX_GRIME", "BASE_GRIME_RATE", "RATE_GROWTH", "VALUE_PER_GRIME",
        "START_GRIME", "THRESHOLD_START", "THRESHOLD_PER_MINUTE", "THRESHOLD_MAX",
        "MAX_ROOM_LEVEL", "ADVANCE_SECONDS", "ADVANCE_DRAIN", "BASE_SPEED", "SPEED_STEP",
        "SPEED_MAX_LEVEL", "BASE_POWER", "POWER_STEP", "POWER_MAX_LEVEL", "MAX_ROOMBAS",
        "OFFLINE_CAP_SECONDS", "SELL_REFUND", "ROOMBA_BASE_COST", "ROOMBA_COST_GROWTH",
        "UPGRADE_COST",
    )
    config = {name: getattr(G, name) for name in names}
    config["roomba_types"] = {k: vars(t) for k, t in G.ROOMBA_TYPES.items()}
    config["regrowth_by_level"] = [G.grime_rate_for_level(n) for n in range(1, 21)]
    return config


class GameLogger:
    def __init__(self, game, directory, debug=False, offline=None, prefix="", meta=None):
        self.game = game
        self.directory = directory
        self.debug = debug
        self.offline = offline      # {"elapsed", "earned", "effective"} or None
        self.prefix = prefix        # e.g. "sim1_seed1_wh131-50_"
        self.meta = meta            # extra info for session_start (e.g. simulation parameters)
        self.path = None
        self.error = None
        self._file = None
        self._t0 = time.monotonic()
        self._prev = None
        self._last_play = 0.0

    def start(self):
        try:
            os.makedirs(self.directory, exist_ok=True)
            stamp = datetime.now().strftime("session_%Y%m%d_%H%M%S")
            n = 1
            while True:     # never append to another run's log (same-second starts)
                suffix = "" if n == 1 else f"_{n}"
                self.path = os.path.join(self.directory, f"{self.prefix}{stamp}{suffix}.jsonl")
                try:
                    self._file = open(self.path, "x", encoding="utf-8")
                    break
                except FileExistsError:
                    n += 1
        except OSError as exc:
            self.error = str(exc)
            self._file = None
            return
        g = self.game
        g.on_event = self.on_game_event
        snap = g.snapshot()
        self._write("session_start", {
            "log_version": LOG_VERSION, "debug_flag": self.debug,
            "config": _config(), "settings": g.settings.to_dict(),
            "room": {"width": g.room.width, "height": g.room.height,
                     "obstacles": len(g.room.obstacles)},
            "offline": self.offline, "sim": self.meta, "snapshot": snap,
        })
        self._prev = snap
        self._last_play = g.play_time

    def close(self):
        if not self._file:
            return
        self._write("session_end", {"snapshot": self.game.snapshot()})
        self.game.on_event = None
        self._file.close()
        self._file = None

    def tick(self):
        """Call every frame; writes a snapshot once enough game time has passed."""
        if self._file and self.game.play_time - self._last_play >= SNAPSHOT_INTERVAL:
            self.snapshot()

    def snapshot(self):
        snap = self.game.snapshot()
        record = dict(snap)
        record["interval"] = self._interval(self._prev, snap)
        self._write("snapshot", record)
        self._prev = snap
        self._last_play = self.game.play_time

    @staticmethod
    def _interval(prev, cur):
        """Rates since the previous snapshot. Grime deltas are None across a room change."""
        dt = cur["play_time"] - prev["play_time"]
        if dt <= 0:
            return None
        pc, cc = prev["counters"], cur["counters"]
        cleaned = cc["grime_cleaned"] - pc["grime_cleaned"]
        regrown = cc["grime_regrown"] - pc["grime_regrown"]
        touches = cc["touches"] - pc["touches"]
        dirty = cc["touches_dirty"] - pc["touches_dirty"]
        same_room = cur["level_time"] >= prev["level_time"]
        earned = cur["lifetime_earned"] - prev["lifetime_earned"]
        return {
            "dt": dt, "earned_per_s": earned / dt,
            "cleaned_per_s": cleaned / dt, "regrown_per_s": regrown / dt,
            "net_grime_per_s": (regrown - cleaned) / dt,
            "grime_delta_per_s": (cur["grime_total"] - prev["grime_total"]) / dt if same_room else None,
            "grime_fraction_delta_per_min": ((cur["grime_fraction"] - prev["grime_fraction"]) * 60 / dt
                                             if same_room else None),
            "touches_per_s": touches / dt,
            "dirty_touch_ratio": dirty / touches if touches else None,
            "grime_per_dirty_touch": cleaned / dirty if dirty else None,
            "room_changed": not same_room,
        }

    def on_game_event(self, name, data):
        self._write(name, data)

    def _write(self, event, data):
        if not self._file:
            return
        g = self.game
        record = {
            "event": event, "wall": datetime.now().isoformat(timespec="milliseconds"),
            "session_t": round(time.monotonic() - self._t0, 2),
            "play_time": g.play_time, "level_time": g.level_time, "room_level": g.room_level,
            "money": g.money, "grime_fraction": g.grime_fraction(),
            "debug_used": g.debug_used,
        }
        record.update(data)
        try:
            self._file.write(json.dumps(record, separators=(",", ":")) + "\n")
            self._file.flush()
        except (OSError, TypeError, ValueError) as exc:
            self.error = str(exc)
            self._file = None
