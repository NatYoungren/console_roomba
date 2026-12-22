"""Write analysis results: summary.json (agent-oriented), CSV tables and report.md."""

import csv
import json
import os

from metrics import clean, fmt_money, fmt_time

GLOSSARY = {
    "time": "All *_s / play_time values are game seconds unless the name says real. "
            "real_* / session_t are wall-clock seconds (game may run at sim_speed x).",
    "room / stint": "One visit to one room level. rooms[] has one entry per stint.",
    "eligible_at_s": "Seconds into the room when grime fraction first dropped below the "
                     "clearability threshold (the room timer starts filling).",
    "wait_after_eligible_s": "duration_s - eligible_at_s: time from first dropping under the "
                             "threshold to entering the next room (>= the room timer length).",
    "entry_income_per_s": "Mean income over the first income_window_s of a room "
                          "(fresh room = max grime = best income).",
    "exit_income_per_s": "Mean income over the last income_window_s of a room (steady state).",
    "spike_vs_prev_exit": "entry_income_per_s / previous room's exit_income_per_s: the income "
                          "jump on entering a new room.",
    "entry_to_exit_income_ratio": "How much income decays within one room (also reflects "
                                 "upgrades bought during the room; see rooms[].purchases).",
    "front_loaded_share_25pct": "Share of the room's earnings made in its first 25% of time.",
    "clean_to_regrow": "grime_cleaned / grime_regrown in the room; >1 means net progress.",
    "capacity_grime_per_s": "Theoretical max grime/s removable: sum over roombas of touch rate * "
                            "power (the log's capacity_est).",
    "capacity_to_regrowth": "capacity_grime_per_s / regrowth_per_sec_total; <1 means the room "
                            "can never be cleaned even with perfect efficiency.",
    "cleaning_efficiency": "Measured cleaned_per_s / capacity_grime_per_s (drops as the room "
                           "gets clean: partial/empty tiles waste touches).",
    "income_vs_theoretical": "earned_per_s / (capacity * VALUE_PER_GRIME).",
    "money_hoard_ratio": "money on hand / lifetime_earned (unspent share).",
    "money_over_cheapest_item": "money / cheapest next roomba/speed/power price.",
    "stat_multiplier": "Upgrade's own stat ratio for that roomba (e.g. speed 3.5->4.0 = 1.143).",
    "capacity_multiplier": "Change in total cleaning capacity (sum over roombas of touch rate * "
                           "power) from the purchase; for an upgrade it is diluted by the "
                           "roombas not upgraded.",
    "cost_per_capacity_pct": "Price per +1% cleaning capacity.",
    "income_seconds_to_afford": "cost / income_before: seconds of income the price represents.",
    "predicted_payback_s": "cost / (baseline income * (capacity_multiplier-1)). Assumes income "
                           "scales with capacity (upper bound: ignores grime depletion).",
    "observed_lift_ratio": "Income in the next snapshot span / span before. Noisy (grime "
                           "depletion, 15-20s windows); null if another purchase/room change "
                           "overlaps. Trust medians (upgrade_summary), not single rows.",
    "affordable_lag_s": "Game seconds between the item first being affordable (snapshot "
                        "resolution) and being bought. null = bought within one snapshot.",
    "income_ceiling_per_s": "projection: VALUE * min(max_capacity * efficiency, regrowth) - "
                            "sustained income bound at fully-upgraded equipment.",
}


def _write_csv(path, rows):
    if not rows:
        return None
    fields = list(rows[0].keys())
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: _flat(row.get(k)) for k in fields})
    return path


def _flat(v):
    if isinstance(v, dict):
        return json.dumps(v, separators=(",", ":"))
    return v


def write_outputs(out_dir, summary, rows):
    os.makedirs(out_dir, exist_ok=True)
    tables = {
        "timeseries.csv": clean(rows), "rooms.csv": clean(summary["rooms"]),
        "upgrades.csv": clean(summary["upgrades"]),
        "milestones.csv": clean(summary["milestones"]),
        "projection.csv": clean(summary["projection"]["rows"]),
    }
    descriptions = {
        "timeseries.csv": "one row per snapshot: raw state, interval rates, derived ratios",
        "rooms.csv": "one row per room stint (levels): timing, income spike, economy",
        "upgrades.csv": "one row per shop purchase: cost, significance, payback, affordability lag",
        "milestones.csv": "time-ordered key events (upgrades, rooms, earnings, income)",
        "projection.csv": "config-based projection for every room level 1..MAX_ROOM_LEVEL",
    }
    files = {"summary.json": "all aggregates, observations, glossary (start here)",
             "report.md": "short human/agent readable digest"}
    for name, data in tables.items():
        if _write_csv(os.path.join(out_dir, name), data):
            files[name] = descriptions[name]
    for name in sorted(os.listdir(out_dir)):
        if name.endswith(".png"):
            files[name] = "plot"
    summary = dict(summary, files=files, glossary=GLOSSARY)
    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(clean(summary), fh, indent=1)
    with open(os.path.join(out_dir, "report.md"), "w", encoding="utf-8") as fh:
        fh.write(render_report(summary))
    return files


def _table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(lines)


def _f(v, fmt="{:.2f}"):
    return "-" if v is None else fmt.format(v)


def _pct(v):
    return "-" if v is None else f"{v * 100:.0f}%"


def render_report(s):
    run, eco = s["run"], s["economy"]
    out = [f"# Balance report: {os.path.basename(run['log_file'])}", ""]
    out.append(f"- play time {fmt_time(run['play_time_s'])} "
               f"(real {fmt_time(run['real_time_s'])}, avg {_f(run['sim_speed_avg'], '{:.1f}')}x), "
               f"final room {run['final_room_level']}, rooms completed {run['rooms_completed']}")
    out.append(f"- lifetime earned {fmt_money(run['lifetime_earned'])}, final income "
               f"{_f(run['final_income_per_s'])}/s, equipment {run['final_equipment']}")
    out.append(f"- spent {fmt_money(eco['total_spent'])} ({_pct(eco['spent_over_earned'])} of "
               f"earned); unspent share of earnings, median {_pct(eco['median_money_hoard_ratio'])}")
    if run.get("sim"):
        sim = run["sim"]
        policy = (f"buy priority {' > '.join(sim['buy_priority'])}" if sim.get("buy_priority")
                  else f"rooms {sim.get('room_policy', '?')}, upgrade order {sim.get('order', '?')}")
        out.append(f"- scripted sim {sim['id']} ({sim['name']}): seed {sim['seed']}, "
                   f"room {sim['width']}x{sim['height']}, dt {sim['dt']}, {policy}")
    if run["warnings"]:
        out += ["", "## Warnings"] + [f"- {w}" for w in run["warnings"]]
    out += ["", "## Observations"] + [f"- [{o['severity']}] {o['message']}"
                                      for o in s["observations"]]

    out += ["", "## Rooms", _table(
        ["room", "dur", "clearable@", "wait", "earned", "avg $/s", "entry $/s", "exit $/s",
         "spike", "clean/regrow"],
        [[str(r["room_level"]) + ("*" if not r["complete"] else ""), fmt_time(r["duration_s"]),
          fmt_time(r["eligible_at_s"]), fmt_time(r["wait_after_eligible_s"]),
          fmt_money(r["earned"]), _f(r["avg_income_per_s"]), _f(r["entry_income_per_s"]),
          _f(r["exit_income_per_s"]), _f(r["spike_vs_prev_exit"]), _f(r["clean_to_regrow"])]
         for r in s["rooms"]]),
        "", "`*` = room not completed (run ended / debug jump)."]

    out += ["", "## Upgrades by item", _table(
        ["item", "bought", "reached/max", "spend", "median income-s to afford",
         "median predicted payback", "median observed lift", "median lag"],
        [[k, v["purchases"], f"{v['reached_level']}/{v['max_level']}", fmt_money(v["total_spend"]),
          fmt_time(v["median_income_seconds_to_afford"]), fmt_time(v["median_predicted_payback_s"]),
          _f(v["median_observed_lift_ratio"], "{:.3f}"), fmt_time(v["median_affordable_lag_s"])]
         for k, v in s["upgrade_summary"].items()])]

    key = [m for m in s["milestones"] if m["category"] in ("room", "earnings")
           or m.get("maxed") or m["key"] in ("roomba_2", "all_upgrades_maxed")]
    out += ["", "## Key milestones", _table(
        ["milestone", "play time", "real", "room", "lifetime earned"],
        [[m["label"], fmt_time(m["play_time"]), fmt_time(m["session_t"]), m["room_level"],
          fmt_money(m["lifetime_earned"])] for m in key])]

    proj = s["projection"]
    if proj.get("rows"):
        out += ["", "## Projection", "- regrowth first exceeds max theoretical capacity at room "
                f"{proj['first_room_where_regrowth_exceeds_max_capacity']}, at observed efficiency "
                f"at room {proj['first_room_where_regrowth_exceeds_effective_capacity']}",
                "- full per-room table: projection.csv"]
    out += ["", "## Files"] + [f"- `{k}`: {v}" for k, v in s["files"].items() if v != "plot"]
    out.append("- `*.png`: plots for visual review")
    return "\n".join(out) + "\n"
