#!/usr/bin/env python3
"""Analyse console_roomba game logs for balance tuning.

    python dev_tools/analyze_log.py                       # newest log in debug/
    python dev_tools/analyze_log.py debug/session_X.jsonl # a specific log
    python dev_tools/analyze_log.py --all                 # every log in debug/

For each log `<dir>/session_X.jsonl` writes `<dir>/session_X_analysis/` containing
summary.json (start here, agent-oriented), report.md, CSV tables and PNG plots.
Plots need matplotlib (`pip install matplotlib`); everything else is stdlib only.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from logparse import find_logs, load_log  # noqa: E402
from metrics import analyze  # noqa: E402
from report import write_outputs  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def analysis_dir(log_path):
    stem = os.path.splitext(os.path.basename(log_path))[0]
    return os.path.join(os.path.dirname(os.path.abspath(log_path)), f"{stem}_analysis")


def run(log_path, out_dir=None, plots=True, quiet=False):
    """Analyse one log. Returns the output directory."""
    log = load_log(log_path)
    summary, rows, stints = analyze(log)
    out_dir = out_dir or analysis_dir(log_path)
    os.makedirs(out_dir, exist_ok=True)
    plot_files = []
    if plots:
        try:
            from plots import make_plots
        except ImportError as exc:
            print(f"  matplotlib unavailable ({exc}); skipping plots", file=sys.stderr)
        else:
            plot_files = make_plots(summary, rows, stints, out_dir)
    write_outputs(out_dir, summary, rows)
    if not quiet:
        print(f"{os.path.basename(log_path)} -> {out_dir}")
        print(f"  {summary['run']['snapshots']} snapshots, {len(summary['rooms'])} rooms, "
              f"{len(summary['upgrades'])} upgrades, {len(plot_files)} plots")
        for w in summary["run"]["warnings"]:
            print(f"  warning: {w}")
    return out_dir


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("path", nargs="?", default=os.path.join(ROOT, "debug"),
                    help="log file or directory of logs (default: <project>/debug)")
    ap.add_argument("--all", action="store_true", help="analyse every log in a directory")
    ap.add_argument("--out-dir", help="output directory (single log only)")
    ap.add_argument("--no-plots", action="store_true", help="skip matplotlib plots")
    args = ap.parse_args(argv)

    logs = find_logs(args.path, include_all=args.all)
    if not logs:
        ap.error(f"no *session_*.jsonl logs found in {args.path}")
    if args.out_dir and len(logs) > 1:
        ap.error("--out-dir only works with a single log")
    for path in logs:
        run(path, args.out_dir, plots=not args.no_plots)
    return 0


if __name__ == "__main__":
    sys.exit(main())
