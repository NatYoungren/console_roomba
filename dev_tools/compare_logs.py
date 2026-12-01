#!/usr/bin/env python3
"""Compare several game logs side by side (e.g. before/after a balance change).

    python dev_tools/compare_logs.py debug/session_A.jsonl debug/session_B.jsonl [...]

The first log is the baseline. Writes comparison.json, comparison.md and plots into
`<dir of first log>/comparisons/<labels>/` (override with --out-dir).
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from logparse import load_log  # noqa: E402
from metrics import analyze, clean, div, fmt_money, fmt_time  # noqa: E402


def _label(path):
    return os.path.splitext(os.path.basename(path))[0].replace("session_", "")


def build_comparison(entries):
    """entries: [(label, summary)]. Returns a JSON-serialisable comparison."""
    base_label, base = entries[0]
    runs = {label: {
        "play_time_s": s["run"]["play_time_s"], "final_room_level": s["run"]["final_room_level"],
        "rooms_completed": s["run"]["rooms_completed"], "lifetime_earned": s["run"]["lifetime_earned"],
        "final_income_per_s": s["run"]["final_income_per_s"],
        "median_money_hoard_ratio": s["economy"]["median_money_hoard_ratio"],
        "geomean_exit_income_growth_per_room":
            s["economy"]["geomean_exit_income_growth_per_room"],
        "debug_used": s["run"]["debug_used"], "warnings": s["run"]["warnings"],
    } for label, s in entries}

    def ms_map(s):
        return {m["key"]: m for m in s["milestones"]}
    maps = {label: ms_map(s) for label, s in entries}
    keys = [k for k in maps[base_label] if sum(k in m for m in maps.values()) >= 2]
    milestones = []
    for k in keys:
        row = {"key": k, "label": maps[base_label][k]["label"], "play_time_s": {}, "vs_baseline": {}}
        for label, _ in entries:
            m = maps[label].get(k)
            row["play_time_s"][label] = m["play_time"] if m else None
            row["vs_baseline"][label] = div(m["play_time"], maps[base_label][k]["play_time"]) \
                if m else None
        milestones.append(row)

    rooms = {}
    for label, s in entries:
        for r in s["rooms"]:
            if r["complete"] and not r["debug_affected"]:
                rooms.setdefault(r["room_level"], {})[label] = {
                    k: r[k] for k in ("duration_s", "eligible_at_s", "avg_income_per_s",
                                      "entry_income_per_s", "exit_income_per_s",
                                      "spike_vs_prev_exit", "clean_to_regrow", "purchases")}
    return {"baseline": base_label, "runs": runs, "milestones": milestones,
            "rooms": {str(k): v for k, v in sorted(rooms.items())}}


def render_md(cmp_, labels):
    out = [f"# Log comparison (baseline: {cmp_['baseline']})", "", "## Runs",
           "| run | play | final room | earned | income/s | median hoard |", "|---|---|---|---|---|---|"]
    for label, r in cmp_["runs"].items():
        hoard = r["median_money_hoard_ratio"]
        out.append(f"| {label} | {fmt_time(r['play_time_s'])} | {r['final_room_level']} | "
                   f"{fmt_money(r['lifetime_earned'])} | "
                   f"{r['final_income_per_s']:.1f} | {'-' if hoard is None else f'{hoard:.0%}'} |")
    out += ["", "## Milestone times (ratio vs baseline in parentheses)",
            "| milestone | " + " | ".join(labels) + " |", "|---|" + "---|" * len(labels)]
    for m in cmp_["milestones"]:
        cells = []
        for label in labels:
            t, ratio = m["play_time_s"][label], m["vs_baseline"][label]
            cells.append("-" if t is None else
                         f"{fmt_time(t)}" + ("" if ratio is None else f" ({ratio:.2f}x)"))
        out.append(f"| {m['label']} | " + " | ".join(cells) + " |")
    out += ["", "## Room duration (clearable-at in parentheses)",
            "| room | " + " | ".join(labels) + " |", "|---|" + "---|" * len(labels)]
    for room, per in cmp_["rooms"].items():
        cells = []
        for label in labels:
            r = per.get(label)
            cells.append("-" if not r else f"{fmt_time(r['duration_s'])} ({fmt_time(r['eligible_at_s'])})")
        out.append(f"| {room} | " + " | ".join(cells) + " |")
    return "\n".join(out) + "\n"


def make_plots(entries, rows_by_label, cmp_, out_dir):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    labels = [label for label, _ in entries]
    files = []

    def save(fig, name):
        fig.tight_layout()
        path = os.path.join(out_dir, name)
        fig.savefig(path, dpi=110)
        plt.close(fig)
        files.append(path)

    fig, (a, b) = plt.subplots(1, 2, figsize=(14, 5.5))
    for label in labels:
        rows = rows_by_label[label]
        t = [r["play_time"] / 3600 for r in rows]
        a.plot(t, [r["lifetime_earned"] for r in rows], label=label)
        b.plot(t, [r["income_per_sec_ema"] for r in rows], label=label, lw=0.9)
    for ax, ylabel in ((a, "lifetime earned (log)"), (b, "income / s (log)")):
        ax.set_yscale("log")
        ax.set_xlabel("play time (h)")
        ax.set_ylabel(ylabel)
        ax.grid(True, alpha=0.25)
        ax.legend(fontsize=8)
    save(fig, "cmp_01_earnings_income.png")

    rooms = cmp_["rooms"]
    if rooms:
        fig, axes = plt.subplots(3, 1, figsize=(12, 10), sharex=True)
        width = 0.8 / len(labels)
        xs = list(range(len(rooms)))
        for i, label in enumerate(labels):
            pos = [x + (i - (len(labels) - 1) / 2) * width for x in xs]
            for ax, key, scale in ((axes[0], "duration_s", 60), (axes[1], "avg_income_per_s", 1),
                                   (axes[2], "spike_vs_prev_exit", 1)):
                ax.bar(pos, [(per.get(label) or {}).get(key) or 0 for per in rooms.values()],
                       width, label=label)
        axes[0].set_ylabel("room duration (s)")
        axes[1].set_ylabel("avg income / s")
        axes[2].set_ylabel("entry spike (x prev exit)")
        axes[2].set_xticks(xs, list(rooms.keys()))
        axes[2].set_xlabel("room level")
        for ax in axes:
            ax.grid(True, alpha=0.25)
        axes[0].legend(fontsize=8)
        save(fig, "cmp_02_rooms.png")

    key_ms = [m for m in cmp_["milestones"] if m["key"].startswith(("room_", "roomba_", "all_"))
              and not m["key"].endswith("clearable")]
    if key_ms:
        fig, ax = plt.subplots(figsize=(12, 6))
        for label in labels:
            ax.plot(range(len(key_ms)), [(m["play_time_s"][label] or float("nan")) / 3600
                                         for m in key_ms], "o-", label=label, ms=4)
        ax.set_xticks(range(len(key_ms)), [m["label"] for m in key_ms], rotation=90, fontsize=7)
        ax.set_ylabel("play time (h)")
        ax.grid(True, alpha=0.25)
        ax.legend(fontsize=8)
        save(fig, "cmp_03_milestones.png")
    return files


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("logs", nargs="+", help="two or more session_*.jsonl files (first = baseline)")
    ap.add_argument("--out-dir")
    ap.add_argument("--no-plots", action="store_true")
    args = ap.parse_args(argv)
    if len(args.logs) < 2:
        ap.error("need at least two logs")

    entries, rows_by_label = [], {}
    for path in args.logs:
        summary, rows, _ = analyze(load_log(path))
        label, n = _label(path), 1
        while label in rows_by_label:
            n += 1
            label = f"{_label(path)}#{n}"
        entries.append((label, summary))
        rows_by_label[label] = rows
    labels = [label for label, _ in entries]
    out_dir = args.out_dir or os.path.join(os.path.dirname(os.path.abspath(args.logs[0])),
                                           "comparisons", "_vs_".join(labels))
    os.makedirs(out_dir, exist_ok=True)
    cmp_ = build_comparison(entries)
    with open(os.path.join(out_dir, "comparison.json"), "w", encoding="utf-8") as fh:
        json.dump(clean(cmp_), fh, indent=1)
    with open(os.path.join(out_dir, "comparison.md"), "w", encoding="utf-8") as fh:
        fh.write(render_md(cmp_, labels))
    plots = []
    if not args.no_plots:
        try:
            plots = make_plots(entries, rows_by_label, cmp_, out_dir)
        except ImportError as exc:
            print(f"matplotlib unavailable ({exc}); skipping plots", file=sys.stderr)
    print(f"comparison of {len(labels)} logs -> {out_dir} ({len(plots)} plots)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
