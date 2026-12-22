# dev_tools

Balance-analysis tooling for the game logs in `debug/` (format: `console_roomba/gamelog.py`).
Core analysis is stdlib-only; plots need matplotlib.

```
python3 -m venv .venv && .venv/bin/pip install matplotlib    # once (or: pip install -e .[dev])
.venv/bin/python dev_tools/analyze_log.py                    # newest log in debug/
.venv/bin/python dev_tools/analyze_log.py debug/session_X.jsonl
.venv/bin/python dev_tools/analyze_log.py --all              # every log in debug/
.venv/bin/python dev_tools/compare_logs.py debug/before.jsonl debug/after.jsonl   # first = baseline
```

Logs from `console_roomba --sim 1` (`sim1_seedN_whW-H_session_*.jsonl`) are found and analysed like any other; their run info is shown in `report.md` / `summary.json` (`run.sim`). Compare sim logs from before/after a balance change with `compare_logs.py` (same seed and size for a fair comparison).

Options: `--no-plots`, `--out-dir DIR` (single log). A truncated/crashed log (no `session_end`) still works.

## Output

For `debug/session_X.jsonl` everything lands in `debug/session_X_analysis/`:

| File | Purpose |
|---|---|
| `summary.json` | **Agent entry point.** Run totals, auto-generated `observations` (with numbers), `milestones`, per-room `rooms`, per-purchase `upgrades`, `upgrade_summary`, `economy`, `projection`, plus a `glossary` and file index. |
| `report.md` | Short digest of the above (tables of rooms, upgrades, milestones). |
| `timeseries.csv` | One row per snapshot: raw state, interval rates, derived ratios (efficiency, capacity/regrowth, hoard ratio...). |
| `rooms.csv`, `upgrades.csv`, `milestones.csv`, `projection.csv` | The same tables as flat CSV. |
| `01`-`07_*.png` | Raw data: money, income, grime, grime flow, equipment, costs vs money, touches. |
| `08`-`17_*.png` | Derived: time per room, entry income spike, income shape within rooms, upgrade significance/value/delay, efficiency, projection to max room, milestones, spend. |

`compare_logs.py` writes `comparison.json`, `comparison.md` and plots to `debug/comparisons/<a>_vs_<b>/`.

## Key metrics

- **Milestones**: first/maxed upgrades (speed/power are per roomba, so only the first roomba to reach a level is listed; `all_upgrades_maxed` needs every roomba owned at the end fully upgraded and the roomba cap reached), each room entered and first clearable, lifetime-earned decades (1K, 5K, 10K, ...), income thresholds. Times are game seconds (`play_time`) plus real seconds (`session_t`).
- **Room entry spike**: `spike_vs_prev_exit` = income in the first 30s of a room / income in the last 30s of the previous room (fresh rooms start at max grime). `entry_to_exit_income_ratio` shows how fast it decays.
- **Room pacing**: `eligible_at_s` (time until the clearability threshold is met, balance-driven) vs `wait_after_eligible_s` (player pacing).
- **Upgrade significance**: `capacity_multiplier` (change in the sum over roombas of touch rate * power; one roomba's upgrade is diluted by the others; `roomba_index` says which roomba), `cost_per_capacity_pct`, `income_seconds_to_afford`, `predicted_payback_s`, `observed_lift_ratio` (noisy; use medians in `upgrade_summary`), `affordable_lag_s` (how long it sat affordable). Equipment (`equipment_entry/exit`, `run.final_equipment`) lists per-roomba speed/power levels; the timeseries has their means.
- **Economy**: unspent share of earnings (`money_hoard_ratio`), spend by category, how often each item was affordable.
- **Capacity vs regrowth**: `capacity_to_regrowth`, `cleaning_efficiency`, and a config-based `projection` of every room level (when regrowth outruns even fully upgraded roombas, income ceiling).

All derived-field definitions are in the `glossary` of `summary.json`.

## Caveats

- Logs recorded with `--debug` may run at high `sim_speed`; `affordable_lag_real_s` and other `real_*` values then reflect a human playing at that speed. Runs using debug cash/room jumps are flagged in `run.warnings`; affected rooms are `debug_affected` and excluded from aggregates.
- Snapshots are ~15-20 game seconds apart, so per-purchase timings and income windows have that resolution.
- The projection's efficiency is measured at the end of the run, so it is state-dependent (it falls as rooms get clean).

## Layout

`logparse.py` (tolerant JSONL loader) -> `metrics.py` (all derivations) -> `report.py` (JSON/CSV/markdown) and `plots.py` (matplotlib). `analyze_log.py` and `compare_logs.py` are the entry points. Tests: `tests/test_dev_tools.py` (plays a short real session through the game logger, then analyses it).
