"""Derive balance metrics from a parsed game log. Stdlib only; every function returns plain
JSON-serialisable data (lists/dicts of numbers) so reports, CSVs and plots share one source.

Terminology
  stint     one visit to one room (a room level can repeat in the log if debug jumps were used)
  interval  the span between two consecutive snapshots (~15-20 game seconds)
  capacity  theoretical grime/s the roombas can remove: sum over roombas of touch rate * power
"""

import math
import statistics
from datetime import datetime

from logparse import ITEMS

SCHEMA_VERSION = 1
STANDARD = "standard"
INCOME_WINDOW_S = 30.0          # window for entry/exit income of a room
MONEY_MILESTONES = [x * 10 ** e for e in range(3, 9) for x in (1, 5)]
INCOME_MILESTONES = [1, 5, 10, 25, 50, 100, 250, 500, 1000]


def sig(x, digits=6):
    """Round to significant digits (keeps files small and diffs readable)."""
    if isinstance(x, float):
        if not math.isfinite(x):
            return None
        return float(f"{x:.{digits}g}")
    return x


def clean(obj):
    if isinstance(obj, dict):
        return {k: clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    return sig(obj)


def div(a, b):
    if a is None or b is None or b == 0:
        return None
    return a / b


def median(values):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def interp(points, x):
    """Piecewise-linear interpolation over sorted (x, y); clamps outside the range."""
    if not points:
        return None
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            return y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


def crossing(points, target):
    """First x where the monotone-ish curve reaches `target` (linear interpolation)."""
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if y1 >= target:
            if y0 >= target or y1 == y0:
                return x1
            return x0 + (x1 - x0) * (target - y0) / (y1 - y0)
    return None


def geomean(values):
    values = [v for v in values if v and v > 0]
    return math.exp(sum(math.log(v) for v in values) / len(values)) if values else None


def fmt_money(v):
    if v is None:
        return "n/a"
    for unit, size in (("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if abs(v) >= size:
            return f"{v / size:.2f}{unit}"
    return f"{v:.0f}"


def fmt_time(s):
    if s is None:
        return "n/a"
    s = float(s)
    if s >= 3600:
        return f"{s / 3600:.2f}h"
    if s >= 120:
        return f"{s / 60:.1f}m"
    return f"{s:.0f}s"


class Formulas:
    """Re-implements the stat formulas from console_roomba/game.py using the logged config."""

    def __init__(self, log):
        cfg = log.config
        self.cfg = cfg
        self.base_speed = cfg.get("BASE_SPEED", 3.0)
        self.speed_step = cfg.get("SPEED_STEP", 0.5)
        self.base_power = cfg.get("BASE_POWER", 1.0)
        self.power_step = cfg.get("POWER_STEP", 0.5)
        self.value = cfg.get("VALUE_PER_GRIME", 0.25)
        self.max_levels = {
            "roomba": cfg.get("MAX_ROOMBAS"), "speed": cfg.get("SPEED_MAX_LEVEL"),
            "power": cfg.get("POWER_MAX_LEVEL"),
        }
        self.max_room = cfg.get("MAX_ROOM_LEVEL")
        self.aspect = self._infer_aspect(log)

    def _infer_aspect(self, log):
        """ASPECT is not in the logged config; recover it from touch_rate_est."""
        w, h = self.cfg.get("ROOMBA_W", 2), self.cfg.get("ROOMBA_H", 2)
        snap = log.start.get("snapshot") or (log.snapshots[0] if log.snapshots else None)
        try:
            speed_sum = sum(e["speed"] for e in snap["equipment"])
            return (snap["touch_rate_est"] / (speed_sum * 2 / math.pi) - h) / w
        except (TypeError, KeyError, ZeroDivisionError):
            return 0.5

    def _mult(self, rtype, key):
        return self.cfg.get("roomba_types", {}).get(rtype, {}).get(key, 1.0)

    def stat(self, item, level, rtype=STANDARD):
        if item == "roomba":
            return level
        if item == "speed":
            return (self.base_speed + self.speed_step * level) * self._mult(rtype, "speed_mult")
        power = (self.base_power + self.power_step * level) * self._mult(rtype, "power_mult")
        return min(self.cfg.get("MAX_GRIME", math.inf), power)

    def touch_rate(self, speed_level, rtype=STANDARD):
        kind = self.cfg.get("roomba_types", {}).get(rtype, {})
        w = kind.get("width", self.cfg.get("ROOMBA_W", 2))
        h = kind.get("height", self.cfg.get("ROOMBA_H", 2))
        return self.stat("speed", speed_level, rtype) * (2 / math.pi) * (h + self.aspect * w)

    def capacity(self, equip):
        """`equip` is a list of [type, speed_level, power_level], one per roomba."""
        return sum(self.touch_rate(s, t) * self.stat("power", p, t) for t, s, p in equip)


def build_timeseries(log, fm):
    rows = []
    for s in log.snapshots:
        iv = s.get("interval") or {}
        nc = s.get("next_cost") or {}
        tiles = s.get("grime_level_tiles") or []
        open_tiles = s.get("open_tiles") or 0
        equip = _equip(s)
        capacity = s.get("capacity_est")
        if capacity is None:
            capacity = fm.capacity(equip)
        affordable_costs = [v for v in nc.values() if v]
        row = {
            "play_time": s["play_time"], "session_t": s.get("session_t"),
            "room_level": s["room_level"], "level_time": s["level_time"],
            "money": s["money"], "lifetime_earned": s.get("lifetime_earned"),
            "income_per_sec_ema": s.get("income_per_sec"),
            "grime_fraction": s["grime_fraction"], "threshold": s.get("threshold"),
            "can_advance": s.get("can_advance"),
            "grime_mean_per_tile": s.get("grime_mean_per_tile"),
            "regrowth_rate": s.get("regrowth_rate"),
            "regrowth_per_sec_total": s.get("regrowth_per_sec_total"),
            "roombas": len(equip),
            "speed_level_mean": _mean([e[1] for e in equip]),
            "power_level_mean": _mean([e[2] for e in equip]),
            "power_mean": _mean([fm.stat("power", e[2], e[0]) for e in equip]),
            "touch_rate_est": s.get("touch_rate_est"),
            "next_cost_roomba": nc.get("roomba"), "next_cost_speed": nc.get("speed"),
            "next_cost_power": nc.get("power"),
            "level_earned": (s.get("level") or {}).get("earned"),
            "interval_dt": iv.get("dt"), "room_changed": iv.get("room_changed"),
            "earned_per_s": iv.get("earned_per_s"), "cleaned_per_s": iv.get("cleaned_per_s"),
            "regrown_per_s": iv.get("regrown_per_s"), "net_grime_per_s": iv.get("net_grime_per_s"),
            "touches_per_s": iv.get("touches_per_s"),
            "dirty_touch_ratio": iv.get("dirty_touch_ratio"),
            "grime_per_dirty_touch": iv.get("grime_per_dirty_touch"),
            "capacity_grime_per_s": capacity,
            "capacity_to_regrowth": div(capacity, s.get("regrowth_per_sec_total")),
            "cleaning_efficiency": div(iv.get("cleaned_per_s"), capacity),
            "touch_efficiency": div(iv.get("touches_per_s"), s.get("touch_rate_est")),
            "income_vs_theoretical": div(iv.get("earned_per_s"), capacity * fm.value),
            "money_hoard_ratio": div(s["money"], s.get("lifetime_earned")),
            "money_over_cheapest_item": div(s["money"], min(affordable_costs)
                                            if affordable_costs else None),
        }
        for i, n in enumerate(tiles):
            row[f"grime_tiles_l{i}_frac"] = div(n, open_tiles)
        rows.append(row)
    return rows


def _mean(values):
    return div(sum(values), len(values))


def _equip(snapshot):
    """Per-roomba [type, speed_level, power_level] from a snapshot (logs written before upgrades
    became per-roomba only have global levels, which then apply to every roomba)."""
    eq = snapshot.get("equipment")
    if eq is None:
        eq = [{"speed_level": snapshot.get("speed_level", 0),
               "power_level": snapshot.get("power_level", 0)}] * snapshot.get("roombas", 1)
    return [[e.get("type", STANDARD), e["speed_level"], e["power_level"]] for e in eq]


def _equip_summary(equip):
    return {"roomba": len(equip), "speed": [e[1] for e in equip], "power": [e[2] for e in equip]}


def _apply(equip, rec):
    """Update `equip` in place for a purchase or sell record."""
    if rec["event"] == "sell":
        if 0 <= rec["roomba"] < len(equip):
            del equip[rec["roomba"]]
    elif rec["item"] == "roomba":
        equip.append([rec.get("roomba_type", STANDARD), 0, 0])
    elif 0 <= rec["roomba"] < len(equip):
        equip[rec["roomba"]][1 if rec["item"] == "speed" else 2] = rec["level"]


def _segment(log):
    """Walk events in order and group them into room stints."""
    snap0 = log.start.get("snapshot") or {}
    equip = _equip(snap0)
    stints = []
    cur = None

    def open_stint(rec, cause, lifetime):
        return {
            "start": rec, "cause": cause, "equip_entry": _equip_summary(equip),
            "entry_lifetime": lifetime, "snaps": [], "purchases": [], "equip_steps": [],
            "advance": None, "threshold": None, "end_reason": None, "end_rec": None,
        }

    def close(reason, rec):
        cur["end_reason"], cur["end_rec"], cur["equip_exit"] = (
            reason, rec, _equip_summary(equip))
        stints.append(cur)

    if not log.start:
        return stints
    cur = open_stint(log.start, "start", snap0.get("lifetime_earned", 0.0))
    last = log.start
    for rec in log.events:
        ev = rec["event"]
        if ev in ("purchase", "sell"):
            before = [list(e) for e in equip]
            _apply(equip, rec)
            if ev == "purchase":
                cur["purchases"].append(rec)
                cur["equip_steps"].append((before, [list(e) for e in equip]))
        elif ev == "snapshot":
            cur["snaps"].append(rec)
            if "equipment" in rec:      # resync in case equipment changed without a record
                equip[:] = _equip(rec)
        elif ev == "threshold_reached" and cur["threshold"] is None:
            cur["threshold"] = rec
        elif ev == "room_advance":
            cur["advance"] = rec
        elif ev == "room_new":
            lifetime = cur["entry_lifetime"] + _level_summary(cur).get("earned", 0.0)
            close("advance" if cur["advance"] else "debug_jump", rec)
            cur = open_stint(rec, rec.get("cause", "unknown"), lifetime)
            cur["new_room"] = rec
        last = rec
    if cur is not None:
        close("session_end" if log.end else "log_truncated", log.end or last)
    return stints


def _level_summary(st):
    if st["advance"]:
        return st["advance"].get("summary") or {}
    end = st["end_rec"] or {}
    snap = end.get("snapshot") or (st["snaps"][-1] if st["snaps"] else {})
    return snap.get("level") or {}


def _earned_curve(st, duration, total):
    pts = {0.0: 0.0}
    for s in st["snaps"]:
        lv = s.get("level") or {}
        if lv.get("time_in_level") is not None:
            pts[lv["time_in_level"]] = lv.get("earned", 0.0)
    pts[duration] = total
    return sorted(pts.items())


def build_stints(log):
    stints = []
    prev_exit_income = None
    for idx, st in enumerate(_segment(log)):
        summ = _level_summary(st)
        start = st["start"]
        duration = summ.get("time_in_level") or 0.0
        earned = summ.get("earned", 0.0)
        complete = st["end_reason"] == "advance"
        curve = _earned_curve(st, duration, earned)
        w = min(INCOME_WINDOW_S, duration / 4) if duration >= 8 else None
        entry_income = div(interp(curve, w), w) if w else None
        exit_income = div(earned - interp(curve, duration - w), w) if w else None
        rates = [(((t0 + t1) / 2), (e1 - e0) / (t1 - t0))
                 for (t0, e0), (t1, e1) in zip(curve, curve[1:]) if t1 > t0]
        thr = st["threshold"]
        adv = st["advance"] or {}
        money_exit = adv.get("money")
        eligible_at = summ.get("eligible_at")
        money_elig = thr["money"] if thr else None
        end_t = st["end_rec"].get("play_time") if st["end_rec"] else None
        real_start, real_end = start.get("session_t"), (st["end_rec"] or {}).get("session_t")
        first_snap = st["snaps"][0] if st["snaps"] else {}
        stints.append({
            "index": idx, "room_level": start["room_level"], "entry_cause": st["cause"],
            "end_reason": st["end_reason"], "complete": complete,
            "debug_affected": st["cause"] == "debug" or st["end_reason"] == "debug_jump",
            "start_play_time": start["play_time"], "end_play_time": end_t,
            "duration_s": duration,
            "real_duration_s": (real_end - real_start) if None not in (real_end, real_start) else None,
            "sim_speed_avg": div(duration, (real_end - real_start)
                                 if None not in (real_end, real_start) else None),
            "regrowth_rate": first_snap.get("regrowth_rate")
            or (st.get("new_room") or {}).get("regrowth_rate"),
            "open_tiles": first_snap.get("open_tiles")
            or (st.get("new_room") or {}).get("open_tiles"),
            "threshold_at_end": summ.get("threshold"),
            "eligible_at_s": eligible_at, "eligible_total_s": summ.get("eligible_time"),
            "wait_after_eligible_s": (duration - eligible_at) if eligible_at is not None else None,
            "min_grime_fraction": summ.get("min_grime_fraction"),
            "end_grime_fraction": summ.get("grime_fraction"),
            "earned": earned, "avg_income_per_s": div(earned, duration),
            "grime_cleaned": summ.get("grime_cleaned"), "grime_regrown": summ.get("grime_regrown"),
            "clean_to_regrow": div(summ.get("grime_cleaned"), summ.get("grime_regrown")),
            "touches": summ.get("touches"),
            "money_at_entry": start.get("money"),
            "money_at_eligible": money_elig,
            "money_before_advance": money_exit,
            "lifetime_earned_at_entry": st["entry_lifetime"],
            "equipment_entry": st["equip_entry"], "equipment_exit": st["equip_exit"],
            "purchases": len(st["purchases"]),
            "purchase_spend": sum(p["cost"] for p in st["purchases"]),
            # income shape: spike on entry vs steady state
            "income_window_s": w, "entry_income_per_s": entry_income,
            "exit_income_per_s": exit_income,
            "entry_to_exit_income_ratio": div(entry_income, exit_income),
            "spike_vs_prev_exit": div(entry_income, prev_exit_income),
            "front_loaded_share_25pct": div(interp(curve, duration * 0.25), earned),
            "peak_income_per_s": max((r for _, r in rates), default=None),
            "min_income_per_s": min((r for _, r in rates), default=None),
            "_curve": curve, "_rates": rates, "_purchases": st["purchases"],
            "_equip_steps": st["equip_steps"],
        })
        if exit_income is not None:
            prev_exit_income = exit_income
    return stints


def public_stints(stints):
    return [{k: v for k, v in s.items() if not k.startswith("_")} for s in stints]


def _level_of(equip, item, idx):
    """Current level of `item` for the roomba at `idx` (the roomba count for item 'roomba')."""
    if item == "roomba":
        return len(equip)
    if idx is None or idx >= len(equip):
        return None
    return equip[idx][1 if item == "speed" else 2]


def build_upgrades(log, fm, stints, rows):
    snaps = log.snapshots
    lifetime_curve = [(r["play_time"], r["lifetime_earned"]) for r in rows
                      if r["lifetime_earned"] is not None]
    start_snap = log.start.get("snapshot") or {}
    if start_snap:
        lifetime_curve.insert(0, (start_snap["play_time"], start_snap.get("lifetime_earned", 0.0)))
    cap0 = fm.capacity(_equip(start_snap))

    out = []
    for st in stints:
        curve, rates = st["_curve"], st["_rates"]
        times = [c[0] for c in curve]
        for p, (eq_before, eq_after) in zip(st["_purchases"], st["_equip_steps"]):
            item, lvl, cost = p["item"], p["level"], p["cost"]
            t = p["level_time"]
            idx = p.get("roomba")
            rtype = eq_after[idx][0] if idx is not None and idx < len(eq_after) else STANDARD
            before, after = fm.stat(item, lvl - 1, rtype), fm.stat(item, lvl, rtype)
            mult = div(after, before)
            cap_before = fm.capacity(eq_before)
            cap_after = fm.capacity(eq_after)
            cap_mult = div(cap_after, cap_before)
            money_before = p["money"] + cost
            # income just before vs just after the purchase
            base = after_rate = None
            for (t0, e0), (t1, e1) in zip(curve, curve[1:]):
                if t1 <= t + 1e-6 and t1 > t0:
                    base = (e1 - e0) / (t1 - t0)
                if t0 >= t - 1e-6 and t1 > t0 and after_rate is None:
                    clean_span = not any(t0 + 1e-6 < q["level_time"] < t1 - 1e-6
                                         for q in st["_purchases"] if q is not p)
                    after_rate = (e1 - e0) / (t1 - t0) if clean_span else None
                    break
            predicted_gain = base * (cap_mult - 1) if base is not None and cap_mult else None
            # how long this purchase was affordable before it was made
            aff_t = aff_real = None
            for s in snaps:
                if s["play_time"] > p["play_time"]:
                    break
                if _level_of(_equip(s), item, idx) == lvl - 1 and s["money"] >= cost:
                    aff_t, aff_real = s["play_time"], s.get("session_t")
                    break
            out.append({
                "index": len(out), "item": item, "level": lvl, "cost": cost,
                "roomba_index": idx,
                "play_time": p["play_time"], "room_level": p["room_level"], "level_time": t,
                "stint_index": st["index"], "money_before": money_before,
                "cost_pct_of_money": 100 * div(cost, money_before),
                "lifetime_earned_at": interp(lifetime_curve, p["play_time"]),
                "stat_before": before, "stat_after": after, "stat_multiplier": mult,
                "capacity_multiplier": cap_mult,
                "capacity_vs_start": div(cap_after, cap0),
                "cost_per_capacity_pct": div(cost, (cap_mult - 1) * 100) if cap_mult else None,
                "baseline_income_per_s": base,
                "income_seconds_to_afford": div(cost, base),
                "predicted_gain_per_s": predicted_gain,
                "predicted_payback_s": div(cost, predicted_gain),
                "observed_income_after_per_s": after_rate,
                "observed_lift_ratio": div(after_rate, base),
                "first_affordable_play_time": aff_t,
                "affordable_lag_s": (p["play_time"] - aff_t) if aff_t is not None else None,
                "affordable_lag_real_s": (p["session_t"] - aff_real)
                if aff_real is not None and p.get("session_t") is not None else None,
                "maxed": fm.max_levels.get(item) == lvl,
            })
    return out


def upgrade_summary(upgrades, fm):
    summary = {}
    for item in ITEMS:
        ups = [u for u in upgrades if u["item"] == item]
        lags = [u["affordable_lag_s"] or 0.0 for u in ups]
        summary[item] = {
            "purchases": len(ups), "max_level": fm.max_levels.get(item),
            "reached_level": max((u["level"] for u in ups), default=None),
            "total_spend": sum(u["cost"] for u in ups),
            "median_income_seconds_to_afford": median([u["income_seconds_to_afford"] for u in ups]),
            "median_predicted_payback_s": median([u["predicted_payback_s"] for u in ups]),
            "median_observed_lift_ratio": median([u["observed_lift_ratio"] for u in ups]),
            "median_affordable_lag_s": median(lags) if lags else None,
        }
    return summary


def build_milestones(log, fm, rows, stints, upgrades):
    ms = []

    def add(key, label, play_time, real=None, room=None, lifetime=None, money=None, **extra):
        ms.append({"key": key, "label": label, "play_time": play_time, "session_t": real,
                   "room_level": room, "lifetime_earned": lifetime, "money": money, **extra})

    lifetime_curve = [(r["play_time"], r["lifetime_earned"]) for r in rows
                      if r["lifetime_earned"] is not None]
    real_curve = [(r["play_time"], r["session_t"]) for r in rows if r["session_t"] is not None]
    seen = set()
    for u in upgrades:
        first_at_level = (u["item"], u["level"]) not in seen
        seen.add((u["item"], u["level"]))
        label = {"roomba": f"roomba #{u['level']}", "speed": f"speed L{u['level']} (first roomba)",
                 "power": f"power L{u['level']} (first roomba)"}[u["item"]]
        # upgrades are per roomba: only the first roomba to reach a level is a milestone
        important = u["item"] == "roomba" or (first_at_level and (
            u["item"] == "power" or u["maxed"] or u["level"] in (1, 5, 10)))
        if important:
            add(f"{u['item']}_{u['level']}", f"bought {label}", u["play_time"],
                interp(real_curve, u["play_time"]), u["room_level"], u["lifetime_earned_at"],
                u["money_before"] - u["cost"], category="upgrade", maxed=u["maxed"])
    final_eq = stints[-1]["equipment_exit"] if stints else None
    maxes = fm.max_levels
    if (upgrades and final_eq and None not in maxes.values()
            and final_eq["roomba"] == maxes["roomba"]
            and all(lv == maxes["speed"] for lv in final_eq["speed"])
            and all(lv == maxes["power"] for lv in final_eq["power"])):
        last = max(upgrades, key=lambda u: u["play_time"])
        add("all_upgrades_maxed", "every roomba owned and fully upgraded", last["play_time"],
            interp(real_curve, last["play_time"]), last["room_level"], last["lifetime_earned_at"],
            category="upgrade")
    for st in stints:
        if st["entry_cause"] == "advance" or st["index"] == 0:
            add(f"room_{st['room_level']}", f"entered room {st['room_level']}",
                st["start_play_time"], interp(real_curve, st["start_play_time"]),
                st["room_level"], st["lifetime_earned_at_entry"], st["money_at_entry"],
                category="room", stint_index=st["index"])
        if st["eligible_at_s"] is not None:
            add(f"room_{st['room_level']}_clearable", f"room {st['room_level']} clearable",
                st["start_play_time"] + st["eligible_at_s"],
                None, st["room_level"], category="threshold", stint_index=st["index"],
                time_into_room_s=st["eligible_at_s"])
    for target in MONEY_MILESTONES:
        t = crossing(lifetime_curve, target)
        if t is not None:
            add(f"earned_{target}", f"lifetime earned {fmt_money(target)}", t,
                interp(real_curve, t), _room_at(rows, t), float(target), category="earnings")
    for target in INCOME_MILESTONES:
        for r in rows:
            if (r["income_per_sec_ema"] or 0) >= target:
                add(f"income_{target}", f"income >= {target}/s", r["play_time"], r["session_t"],
                    r["room_level"], r["lifetime_earned"], r["money"], category="income")
                break
    ms.sort(key=lambda m: m["play_time"])
    return ms


def _room_at(rows, t):
    room = rows[0]["room_level"] if rows else None
    for r in rows:
        if r["play_time"] > t:
            break
        room = r["room_level"]
    return room


def build_economy(log, fm, rows, stints, upgrades):
    start_snap = log.start.get("snapshot") or {}
    final = (log.end or {}).get("snapshot") or (log.snapshots[-1] if log.snapshots else {})
    earned = (final.get("lifetime_earned", 0.0)) - start_snap.get("lifetime_earned", 0.0)
    spend = {item: sum(u["cost"] for u in upgrades if u["item"] == item) for item in ITEMS}
    total_spent = sum(spend.values())
    afford = {}
    for item in ITEMS:
        flags = [(r[f"next_cost_{item}"], r["money"]) for r in rows
                 if r[f"next_cost_{item}"] is not None]
        afford[item] = div(sum(1 for c, m in flags if m >= c), len(flags)) if flags else None
    return {
        "lifetime_earned": earned, "total_spent": total_spent, "spend_by_category": spend,
        "spend_share": {k: div(v, total_spent) for k, v in spend.items()},
        "spent_over_earned": div(total_spent, earned),
        "final_money": final.get("money"),
        "median_money_hoard_ratio": median([r["money_hoard_ratio"] for r in rows]),
        "final_money_hoard_ratio": div(final.get("money"), final.get("lifetime_earned")),
        "fraction_snapshots_item_affordable": afford,
        "geomean_exit_income_growth_per_room": geomean(
            [div(b["exit_income_per_s"], a["exit_income_per_s"])
             for a, b in zip(stints, stints[1:])
             if a["complete"] and not a["debug_affected"] and not b["debug_affected"]]),
        "final_income_per_s": final.get("income_per_sec"),
    }


# Static projection computed from the game config, not from a log.
def build_projection(log, fm, rows, stints):
    cfg = log.config
    if not cfg or not fm.max_room:
        return {"rows": [], "notes": ["no config available"]}
    tiles = median([r["open_tiles"] for r in log.snapshots if r.get("open_tiles")]) or 0
    cap_max = fm.capacity([[STANDARD, fm.max_levels["speed"] or 0, fm.max_levels["power"] or 0]]
                          * (fm.max_levels["roomba"] or 1))
    late = [r["cleaning_efficiency"] for r in rows[-max(5, len(rows) // 5):]
            if r["cleaning_efficiency"] is not None]
    eff = median(late) if late else None
    completed = {s["room_level"]: s for s in stints if s["complete"] and not s["debug_affected"]}
    out = []
    for n in range(1, fm.max_room + 1):
        regrow = cfg["BASE_GRIME_RATE"] * cfg["RATE_GROWTH"] ** (n - 1) * tiles
        ceiling = fm.value * min(cap_max, regrow) if eff is None else \
            fm.value * min(cap_max * eff, regrow)
        out.append({
            "room_level": n, "regrowth_per_sec_total": regrow,
            "capacity_at_max_upgrades": cap_max,
            "capacity_to_regrowth_at_max": div(cap_max, regrow),
            "income_ceiling_per_s": ceiling,
            "observed_avg_income_per_s": (completed[n]["avg_income_per_s"] if n in completed
                                          else None),
            "observed_duration_s": completed[n]["duration_s"] if n in completed else None,
        })
    parity = next((r["room_level"] for r in out if r["capacity_to_regrowth_at_max"] < 1), None)
    parity_eff = next((r["room_level"] for r in out
                       if eff and r["capacity_to_regrowth_at_max"] * eff < 1), None)
    return {
        "assumptions": {"open_tiles": tiles, "max_capacity_grime_per_s": cap_max,
                        "observed_late_cleaning_efficiency": eff,
                        "aspect_inferred": fm.aspect},
        "first_room_where_regrowth_exceeds_max_capacity": parity,
        "first_room_where_regrowth_exceeds_effective_capacity": parity_eff,
        "rows": out,
    }


def build_observations(log, fm, rows, stints, upgrades, economy, projection, run):
    obs = []

    def add(oid, severity, message, **data):
        obs.append({"id": oid, "severity": severity, "message": message, "data": data})

    done = [s for s in stints if s["complete"] and not s["debug_affected"]]
    if run.get("sim_speed_max") and run["sim_speed_max"] > 1.5 and not run.get("sim"):
        add("sim_speed", "info",
            f"Game ran up to {run['sim_speed_max']:.0f}x real time; real-time lag figures "
            "(affordable_lag_real_s) reflect a human reacting at that speed.",
            avg=run.get("sim_speed_avg"), max=run["sim_speed_max"])
    hoard = economy["median_money_hoard_ratio"]
    if hoard is not None and hoard > 0.3:
        add("money_hoarded", "warn",
            f"Median {hoard:.0%} of lifetime earnings sat unspent; money is not the progression "
            "gate (check clearability threshold / grime instead).",
            median_hoard_ratio=hoard, final_hoard_ratio=economy["final_money_hoard_ratio"])
    if len(done) >= 3:
        med = median([s["duration_s"] for s in done])
        slow = [s for s in done if s["duration_s"] > 2 * med]
        if slow:
            add("slow_rooms", "info",
                f"{len(slow)} room(s) took >2x the median duration ({fmt_time(med)}): "
                + ", ".join(f"R{s['room_level']}={fmt_time(s['duration_s'])}" for s in slow),
                median_duration_s=med, rooms=[s["room_level"] for s in slow])
    lag = [s for s in done if s["wait_after_eligible_s"] is not None
           and s["duration_s"] > 0 and s["wait_after_eligible_s"] / s["duration_s"] > 0.5]
    if lag:
        add("waiting_after_eligible", "info",
            f"{len(lag)} room(s) spent >50% of their time already clearable before advancing "
            "(grime hovering around the threshold, so the room timer kept draining): "
            + ", ".join(f"R{s['room_level']}" for s in lag),
            rooms=[s["room_level"] for s in lag])
    spikes = [(s["room_level"], s["spike_vs_prev_exit"]) for s in stints
              if s["spike_vs_prev_exit"] is not None and not s["debug_affected"]]
    if spikes:
        high = [x for x in spikes if x[1] >= 1.5]
        add("entry_income_spike", "info" if not high else "warn",
            f"Entering a fresh room multiplies income by median "
            f"{median([x[1] for x in spikes]):.2f}x (max {max(x[1] for x in spikes):.2f}x at "
            f"R{max(spikes, key=lambda x: x[1])[0]}); {len(high)} room(s) >=1.5x.",
            median=median([x[1] for x in spikes]), max=max(x[1] for x in spikes),
            rooms_ge_1_5x=[x[0] for x in high])
    regress = [b["room_level"] for a, b in zip(done, done[1:])
               if a["exit_income_per_s"] and b["exit_income_per_s"]
               and b["exit_income_per_s"] < 0.9 * a["exit_income_per_s"]]
    if regress:
        add("income_regression", "warn",
            "Steady-state (exit) income fell >10% vs the previous room at: "
            + ", ".join(f"R{r}" for r in regress) + " (regrowth scaling outpacing upgrades).",
            rooms=regress)
    if upgrades:
        trivial = [u for u in upgrades if u["income_seconds_to_afford"] is not None
                   and u["income_seconds_to_afford"] < 5]
        slow_pay = [u for u in upgrades if u["predicted_payback_s"] is not None
                    and u["predicted_payback_s"] > 1800]
        add("upgrade_affordability", "info",
            f"{len(trivial)}/{len(upgrades)} upgrades cost <5s of income when bought; "
            f"{len(slow_pay)} had predicted payback >30min.",
            trivial=len(trivial), slow_payback=len(slow_pay), total=len(upgrades))
        lags = [u["affordable_lag_s"] for u in upgrades if u["affordable_lag_s"] is not None]
        if lags and median(lags) > 60:
            add("purchases_delayed", "info",
                f"Median upgrade was bought {fmt_time(median(lags))} (game time) after it first "
                "became affordable.", median_lag_s=median(lags))
        maxed = [u for u in upgrades if u["maxed"]]
        if maxed:
            firsts = {}
            for u in maxed:
                firsts.setdefault(u["item"], u)
            add("maxed_items", "info", "Maxed: " + ", ".join(
                f"{item} x{sum(1 for u in maxed if u['item'] == item)}, first at "
                f"{fmt_time(u['play_time'])} (R{u['room_level']})" for item, u in firsts.items()),
                items={item: u["play_time"] for item, u in firsts.items()})
    p = projection.get("first_room_where_regrowth_exceeds_max_capacity")
    pe = projection.get("first_room_where_regrowth_exceeds_effective_capacity")
    if p or pe:
        add("capacity_wall", "info",
            f"Even fully upgraded, regrowth outpaces theoretical capacity from room {p} "
            f"(from room {pe} at observed cleaning efficiency).",
            theoretical=p, effective=pe,
            efficiency=projection["assumptions"]["observed_late_cleaning_efficiency"])
    return obs


def build_run(log, rows, stints):
    final = (log.end or {}).get("snapshot") or (log.snapshots[-1] if log.snapshots else {})
    start_snap = log.start.get("snapshot") or {}
    ratios = [div(b["play_time"] - a["play_time"], b["session_t"] - a["session_t"])
              for a, b in zip(log.snapshots, log.snapshots[1:])
              if b.get("session_t") is not None and a.get("session_t") is not None]
    ratios = [r for r in ratios if r]
    end_rec = log.end or (log.events[-1] if log.events else {})
    return {
        "log_file": log.path, "log_version": log.start.get("log_version"),
        "started_wall": log.start.get("wall"), "ended_wall": end_rec.get("wall"),
        "session_ended_cleanly": log.end is not None,
        "records": len(log.events), "snapshots": len(log.snapshots),
        "play_time_s": end_rec.get("play_time", 0.0) - log.start.get("play_time", 0.0),
        "real_time_s": end_rec.get("session_t"),
        "sim_speed_avg": div(end_rec.get("play_time", 0.0) - log.start.get("play_time", 0.0),
                             end_rec.get("session_t")),
        "sim_speed_max": max(ratios) if ratios else None,
        "sim": log.start.get("sim"),
        "debug_flag": log.start.get("debug_flag"),
        "debug_used": any(e.get("debug_used") for e in log.events),
        "final_room_level": final.get("room_level"), "rooms_completed": sum(
            1 for s in stints if s["complete"]),
        "final_equipment": _equip_summary(_equip(final)) if final else None,
        "lifetime_earned": final.get("lifetime_earned"),
        "final_income_per_s": final.get("income_per_sec"),
        "warnings": list(log.warnings),
    }


def analyze(log):
    """Run every analysis. Returns (summary dict, rows, stints_with_private_fields)."""
    fm = Formulas(log)
    rows = build_timeseries(log, fm)
    stints = build_stints(log)
    upgrades = build_upgrades(log, fm, stints, rows)
    milestones = build_milestones(log, fm, rows, stints, upgrades)
    economy = build_economy(log, fm, rows, stints, upgrades)
    projection = build_projection(log, fm, rows, stints)
    run = build_run(log, rows, stints)
    observations = build_observations(log, fm, rows, stints, upgrades, economy, projection, run)
    cfg = {k: v for k, v in log.config.items() if k != "regrowth_by_level"}
    summary = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "run": run, "observations": observations, "config": cfg,
        "milestones": milestones, "rooms": public_stints(stints),
        "upgrades": upgrades, "upgrade_summary": upgrade_summary(upgrades, fm),
        "economy": economy, "projection": projection,
    }
    return summary, rows, stints
