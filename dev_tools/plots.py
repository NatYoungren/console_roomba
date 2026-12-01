"""matplotlib plots for one analysed log. Raw data first (01-07), derived tuning views after (08+)."""

import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

COLORS = {"roomba": "#1f77b4", "speed": "#2ca02c", "power": "#d62728", "room": "#9467bd"}
DPI = 110


class Ctx:
    """Shared plotting state: time axis scaling and room-change markers."""

    def __init__(self, summary, rows, stints, out_dir):
        self.s, self.rows, self.stints, self.out = summary, rows, stints, out_dir
        total = summary["run"]["play_time_s"] or 1.0
        self.unit, self.div = ("h", 3600.0) if total > 7200 else ("min", 60.0)
        self.t = self.col("play_time") / self.div
        self.room_starts = [(st["start_play_time"] / self.div, st["room_level"])
                            for st in stints if st["entry_cause"] != "start"]
        self.files = []

    def col(self, key, mask_straddle=False):
        vals = np.array([np.nan if r.get(key) is None else float(r[key]) for r in self.rows])
        if mask_straddle:
            for i, r in enumerate(self.rows):
                if r.get("room_changed"):
                    vals[i] = np.nan
        return vals

    @property
    def xlabel(self):
        return f"play time ({self.unit})"

    def mark_rooms(self, ax, labels=True):
        for x, room in self.room_starts:
            ax.axvline(x, color="grey", lw=0.6, ls=":", alpha=0.7, zorder=0)
            if labels:
                ax.text(x, 1.0, f"R{room}", transform=ax.get_xaxis_transform(), fontsize=6,
                        color="grey", ha="center", va="bottom")

    def save(self, fig, name, title=None):
        if title:
            fig.suptitle(title, fontsize=11)
        fig.tight_layout()
        path = os.path.join(self.out, name)
        fig.savefig(path, dpi=DPI)
        plt.close(fig)
        self.files.append(path)


def _grid(ax):
    ax.grid(True, alpha=0.25)


# --- raw data --------------------------------------------------------------------------
def plot_money(c):
    fig, (a, b) = plt.subplots(2, 1, figsize=(11, 7), sharex=True,
                               gridspec_kw={"height_ratios": [3, 1]})
    a.plot(c.t, c.col("lifetime_earned"), label="lifetime earned", color="#1f77b4")
    a.plot(c.t, c.col("money"), label="money on hand", color="#ff7f0e")
    a.set_yscale("log")
    a.set_ylabel("money (log)")
    a.legend(loc="upper left")
    c.mark_rooms(a)
    b.plot(c.t, c.col("money_hoard_ratio"), color="#8c564b")
    b.set_ylabel("unspent / earned")
    b.set_ylim(0, 1.05)
    b.set_xlabel(c.xlabel)
    for ax in (a, b):
        _grid(ax)
    c.save(fig, "01_money_earnings.png", "Money and lifetime earnings (dotted = new room)")


def plot_income(c):
    fig, ax = plt.subplots(figsize=(11, 5))
    ax.plot(c.t, c.col("earned_per_s", True), lw=0.8, alpha=0.6, label="income / s (per snapshot)")
    ax.plot(c.t, c.col("income_per_sec_ema"), lw=1.2, color="#d62728",
            label="game income_per_sec (10s EMA)")
    ax.set_yscale("log")
    ax.set_xlabel(c.xlabel)
    ax.set_ylabel("money / game s (log)")
    ax.legend(loc="upper left")
    c.mark_rooms(ax)
    _grid(ax)
    c.save(fig, "02_income.png", "Income rate (spikes at dotted lines = entering a fresh room)")


def plot_grime(c):
    fig, (a, b) = plt.subplots(2, 1, figsize=(11, 7), sharex=True,
                               gridspec_kw={"height_ratios": [2, 1]})
    a.plot(c.t, c.col("grime_fraction"), label="grime fraction", color="#7f4f24")
    a.plot(c.t, c.col("threshold"), label="clearable threshold", color="#2ca02c", ls="--")
    a.set_ylabel("grime fraction")
    a.legend(loc="upper right")
    c.mark_rooms(a)
    series = [c.col(f"grime_tiles_l{i}_frac") for i in range(5)]
    if not np.isnan(series[0]).all():
        b.stackplot(c.t, series, labels=[f"level {i}" for i in range(5)],
                    colors=["#f0f0f0", "#d9c9a3", "#b89b5e", "#8c6a2f", "#4a3410"])
        b.legend(loc="upper right", ncol=5, fontsize=7)
    b.set_ylabel("share of tiles")
    b.set_xlabel(c.xlabel)
    for ax in (a, b):
        _grid(ax)
    c.save(fig, "03_grime.png", "Grime fraction vs threshold, and tile grime-level distribution")


def plot_grime_flow(c):
    fig, ax = plt.subplots(figsize=(11, 5))
    ax.plot(c.t, c.col("cleaned_per_s", True), label="cleaned / s", color="#2ca02c", lw=0.9)
    ax.plot(c.t, c.col("regrown_per_s", True), label="regrown / s", color="#d62728", lw=0.9)
    ax.plot(c.t, c.col("capacity_grime_per_s"), label="theoretical capacity (touch rate x power)",
            color="#1f77b4", ls="--", lw=1)
    ax.plot(c.t, c.col("regrowth_per_sec_total"), label="regrowth at full room (config)",
            color="#ff7f0e", ls="--", lw=1)
    ax.set_xlabel(c.xlabel)
    ax.set_ylabel("grime / game s")
    ax.legend(loc="upper left")
    c.mark_rooms(ax)
    _grid(ax)
    c.save(fig, "04_grime_flow.png", "Grime removed vs regrown")


def plot_equipment(c):
    keys = [("room_level", "room level", COLORS["room"]), ("roombas", "roombas", COLORS["roomba"]),
            ("speed_level", "speed level", COLORS["speed"]),
            ("power_level", "power level", COLORS["power"])]
    fig, axes = plt.subplots(len(keys), 1, figsize=(11, 8), sharex=True)
    for ax, (key, label, color) in zip(axes, keys):
        ax.step(c.t, c.col(key), where="post", color=color)
        ax.set_ylabel(label)
        _grid(ax)
    for u in c.s["upgrades"]:
        axes[1 + ("roomba", "speed", "power").index(u["item"])].axvline(
            u["play_time"] / c.div, color=COLORS[u["item"]], lw=0.4, alpha=0.5)
    axes[-1].set_xlabel(c.xlabel)
    c.save(fig, "05_equipment_progression.png", "Room level and equipment over time")


def plot_costs(c):
    fig, ax = plt.subplots(figsize=(11, 5.5))
    for item in ("roomba", "speed", "power", "room"):
        ax.plot(c.t, c.col(f"next_cost_{item}"), color=COLORS[item], label=f"next {item} cost",
                drawstyle="steps-post")
    ax.plot(c.t, c.col("money"), color="black", lw=1.2, label="money on hand")
    ax.set_yscale("log")
    ax.set_xlabel(c.xlabel)
    ax.set_ylabel("money (log)")
    ax.legend(loc="upper left", ncol=2)
    c.mark_rooms(ax, labels=False)
    _grid(ax)
    c.save(fig, "06_costs_vs_money.png",
           "Next purchase costs vs money on hand (money far above a cost = not a gate)")


def plot_touches(c):
    fig, axes = plt.subplots(3, 1, figsize=(11, 8), sharex=True)
    axes[0].plot(c.t, c.col("touches_per_s", True), label="measured", lw=0.8)
    axes[0].plot(c.t, c.col("touch_rate_est"), label="estimated (formula)", ls="--", lw=1)
    axes[0].set_ylabel("tiles touched / s")
    axes[0].legend(loc="upper left")
    axes[1].plot(c.t, c.col("dirty_touch_ratio", True), color="#8c564b", lw=0.8)
    axes[1].set_ylabel("dirty touch ratio")
    axes[2].plot(c.t, c.col("grime_per_dirty_touch", True), color="#17becf", lw=0.8)
    axes[2].plot(c.t, c.col("power"), color="#d62728", ls="--", lw=1, label="power (max per touch)")
    axes[2].set_ylabel("grime / dirty touch")
    axes[2].legend(loc="upper left")
    axes[2].set_xlabel(c.xlabel)
    for ax in axes:
        _grid(ax)
        c.mark_rooms(ax, labels=False)
    c.save(fig, "07_touches.png", "Touch statistics")


# --- derived ---------------------------------------------------------------------------
def plot_room_durations(c):
    rooms = c.s["rooms"]
    x = np.arange(len(rooms))
    labels = [str(r["room_level"]) + ("*" if not r["complete"] else "") for r in rooms]
    to_elig = np.array([r["eligible_at_s"] if r["eligible_at_s"] is not None else r["duration_s"]
                        for r in rooms]) / 60
    wait = np.array([r["wait_after_eligible_s"] or 0 for r in rooms]) / 60
    fig, (a, b) = plt.subplots(2, 1, figsize=(11, 8), sharex=True)
    a.bar(x, to_elig, color="#1f77b4", label="time until clearable (balance-driven)")
    a.bar(x, wait, bottom=to_elig, color="#c7c7c7", label="wait after clearable (player pacing)")
    a.set_ylabel("minutes in room")
    a.legend()
    b.bar(x, [r["clean_to_regrow"] or 0 for r in rooms], color="#2ca02c")
    b.axhline(1, color="black", lw=0.8, ls="--")
    b.set_ylabel("grime cleaned / regrown")
    b.set_xticks(x, labels)
    b.set_xlabel("room level  (* = not completed)")
    for ax in (a, b):
        _grid(ax)
    c.save(fig, "08_room_durations.png", "Time per room, and cleaning dominance over regrowth")


def plot_income_spike(c):
    rooms = [r for r in c.s["rooms"] if r["entry_income_per_s"] is not None]
    if not rooms:
        return
    x = np.arange(len(rooms))
    fig, (a, b) = plt.subplots(2, 1, figsize=(11, 8), sharex=True)
    w = 0.4
    a.bar(x - w / 2, [r["entry_income_per_s"] for r in rooms], w, label="entry income (first 30s)",
          color="#ff7f0e")
    a.bar(x + w / 2, [r["exit_income_per_s"] for r in rooms], w, label="exit income (last 30s)",
          color="#1f77b4")
    a.set_yscale("log")
    a.set_ylabel("money / s (log)")
    a.legend()
    b.plot(x, [np.nan if r["spike_vs_prev_exit"] is None else r["spike_vs_prev_exit"]
               for r in rooms], "o-", color="#d62728", label="spike: entry / previous exit")
    b.plot(x, [np.nan if r["entry_to_exit_income_ratio"] is None else r["entry_to_exit_income_ratio"]
               for r in rooms], "s--", color="#9467bd", label="in-room decay: entry / exit")
    b.axhline(1, color="black", lw=0.8)
    b.set_ylabel("ratio")
    b.legend()
    b.set_xticks(x, [str(r["room_level"]) for r in rooms])
    b.set_xlabel("room level")
    for ax in (a, b):
        _grid(ax)
    c.save(fig, "09_income_spike_per_room.png", "Income spike on entering a room, and decay inside it")


def plot_income_vs_room_time(c):
    stints = [s for s in c.stints if s["_rates"] and not s["debug_affected"]]
    if not stints:
        return
    fig, (a, b) = plt.subplots(1, 2, figsize=(13, 5.5))
    cmap = plt.get_cmap("viridis")
    for i, s in enumerate(stints):
        color = cmap(i / max(1, len(stints) - 1))
        t = np.array([p[0] for p in s["_rates"]]) / 60
        r = np.array([p[1] for p in s["_rates"]])
        a.plot(t, r, color=color, lw=1, label=f"R{s['room_level']}")
        if s["entry_income_per_s"]:
            b.plot(t, r / s["entry_income_per_s"], color=color, lw=1)
    a.set_yscale("log")
    a.set_ylabel("money / s (log)")
    b.set_ylabel("income / entry income")
    b.axhline(1, color="black", lw=0.6)
    b.set_ylim(0, 3)    # the first room (slow ramp-up) would otherwise dominate the scale
    for ax in (a, b):
        ax.set_xlabel("minutes since entering room")
        _grid(ax)
    if len(stints) <= 20:
        a.legend(fontsize=7, ncol=2)
    c.save(fig, "10_income_vs_room_time.png",
           "Income shape within each room (raw, and normalised to entry income)")


def _by_item(ups):
    return {item: [u for u in ups if u["item"] == item] for item in ("roomba", "speed", "power")}


def _nan(v):
    return np.nan if v is None else v


def plot_upgrade_significance(c):
    ups = c.s["upgrades"]
    if not ups:
        return
    fig, axes = plt.subplots(2, 2, figsize=(12, 8))
    for item, us in _by_item(ups).items():
        if not us:
            continue
        kw = dict(color=COLORS[item], label=item, s=22)
        x = [u["play_time"] / c.div for u in us]
        axes[0, 0].scatter(x, [u["cost"] for u in us], **kw)
        axes[0, 1].scatter(x, [(_nan(u["capacity_multiplier"]) - 1) * 100 for u in us], **kw)
        axes[1, 0].scatter(x, [_nan(u["income_seconds_to_afford"]) for u in us], **kw)
        axes[1, 1].scatter(x, [_nan(u["predicted_payback_s"]) for u in us], **kw)
    axes[0, 0].set_yscale("log")
    axes[0, 0].set_ylabel("price")
    axes[0, 1].set_ylabel("capacity gain (%)")
    axes[1, 0].set_yscale("log")
    axes[1, 0].set_ylabel("price in seconds of income")
    axes[1, 1].set_yscale("log")
    axes[1, 1].set_ylabel("predicted payback (s)")
    axes[1, 1].axhline(1800, color="grey", ls="--", lw=0.8)
    for ax in axes.ravel():
        ax.set_xlabel(c.xlabel)
        _grid(ax)
    axes[0, 0].legend()
    for u in ups:
        if u["maxed"]:
            for ax in axes.ravel():
                ax.axvline(u["play_time"] / c.div, color=COLORS[u["item"]], lw=0.7, ls=":")
    c.save(fig, "11_upgrade_significance.png",
           "Upgrade significance: price, capacity gain, income-seconds, predicted payback")


def plot_upgrade_value(c):
    good = [u for u in c.s["upgrades"] if u["predicted_gain_per_s"] and u["predicted_gain_per_s"] > 0]
    if not good:
        return
    fig, (a, b) = plt.subplots(1, 2, figsize=(13, 6))
    for item, us in _by_item(good).items():
        if us:
            a.scatter([u["cost"] for u in us], [u["predicted_gain_per_s"] for u in us],
                      color=COLORS[item], label=item, s=24)
    a.set_xscale("log")
    a.set_yscale("log")
    xs = np.array(a.get_xlim())
    for pay, ls in ((60, "-"), (600, "--"), (3600, ":")):
        a.plot(xs, xs / pay, color="grey", ls=ls, lw=0.8, label=f"payback {pay}s")
    a.set_xlim(xs)
    a.set_xlabel("price")
    a.set_ylabel("predicted income gain / s")
    a.legend(fontsize=7)
    obs = [u for u in c.s["upgrades"] if u["observed_lift_ratio"] is not None]
    for item, us in _by_item(obs).items():
        if us:
            b.scatter([u["capacity_multiplier"] for u in us],
                      [u["observed_lift_ratio"] for u in us], color=COLORS[item], label=item, s=24)
    lim = [1, max([u["capacity_multiplier"] for u in obs] + [1.5])]
    b.plot(lim, lim, color="grey", ls="--", lw=0.8, label="ideal (income ~ capacity)")
    b.axhline(1, color="black", lw=0.6)
    b.set_xlabel("capacity multiplier of the purchase")
    b.set_ylabel("observed income ratio (after / before)")
    b.legend(fontsize=7)
    for ax in (a, b):
        _grid(ax)
    c.save(fig, "12_upgrade_value.png",
           "Upgrade value: price vs predicted gain (iso-payback lines); observed vs ideal lift (noisy)")


def plot_affordability_lag(c):
    ups = c.s["upgrades"]
    if not ups:
        return
    fig, ax = plt.subplots(figsize=(12, 5))
    ax.bar(range(len(ups)), [(u["affordable_lag_s"] or 0) / 60 for u in ups],
           color=[COLORS[u["item"]] for u in ups])
    ax.set_xticks(range(len(ups)), [f"{u['item'][0].upper()}{u['level']}" for u in ups],
                  rotation=90, fontsize=7)
    ax.set_ylabel("game minutes between affordable and bought")
    ax.set_xlabel("purchase (R=roomba, S=speed, P=power + new level)")
    _grid(ax)
    c.save(fig, "13_purchase_delay.png",
           "How long each upgrade sat affordable before purchase (snapshot resolution)")


def plot_efficiency(c):
    fig, axes = plt.subplots(3, 1, figsize=(11, 9), sharex=True)
    axes[0].plot(c.t, c.col("cleaning_efficiency", True), lw=0.8, color="#2ca02c")
    axes[0].set_ylabel("cleaned / capacity")
    axes[1].plot(c.t, c.col("capacity_to_regrowth"), color="#1f77b4")
    axes[1].axhline(1, color="black", ls="--", lw=0.8)
    axes[1].set_yscale("log")
    axes[1].set_ylabel("capacity / regrowth (log)")
    axes[2].plot(c.t, c.col("income_vs_theoretical", True), lw=0.8, color="#ff7f0e")
    axes[2].set_ylabel("income / theoretical max")
    axes[2].set_xlabel(c.xlabel)
    for ax in axes:
        _grid(ax)
        c.mark_rooms(ax, labels=False)
    c.save(fig, "14_efficiency.png", "Cleaning efficiency and capacity vs regrowth")


def plot_projection(c):
    rows = c.s["projection"].get("rows") or []
    if not rows:
        return
    n = [r["room_level"] for r in rows]
    fig, (a, b) = plt.subplots(2, 1, figsize=(11, 9), sharex=True)
    a.plot(n, [r["regrowth_per_sec_total"] for r in rows], label="regrowth / s (full room)",
           color="#d62728")
    a.plot(n, [r["capacity_at_max_upgrades"] for r in rows], label="max-upgrade capacity",
           color="#1f77b4", ls="--")
    eff = c.s["projection"]["assumptions"].get("observed_late_cleaning_efficiency")
    if eff:
        a.plot(n, [r["capacity_at_max_upgrades"] * eff for r in rows],
               label=f"capacity x observed efficiency ({eff:.2f})", color="#1f77b4", ls=":")
    a.set_yscale("log")
    a.set_ylabel("grime / s (log)")
    a.legend()
    b.plot(n, [r["income_ceiling_per_s"] for r in rows], label="income ceiling (max upgrades)",
           color="#2ca02c")
    obs = [(r["room_level"], r["observed_avg_income_per_s"]) for r in rows
           if r["observed_avg_income_per_s"]]
    if obs:
        b.scatter(*zip(*obs), color="black", label="observed avg income (completed rooms)", s=22)
    b.plot(n, [r["room_cost"] for r in rows], label="room price", color="#9467bd")
    b.set_yscale("log")
    b.set_ylabel("money (/s for income) (log)")
    b.set_xlabel("room level")
    b.legend()
    for ax in (a, b):
        _grid(ax)
    c.save(fig, "15_projection.png", "Config-based projection for all room levels")


def plot_milestones(c):
    ms = c.s["milestones"]
    fig, ax = plt.subplots(figsize=(12, 6))
    ax.plot(c.t, c.col("lifetime_earned"), color="#1f77b4")
    ax.set_yscale("log")
    shown = [m for m in ms if m["category"] == "upgrade" and (m.get("maxed") or
             m["key"].startswith("roomba_") or m["key"] == "all_upgrades_maxed")]
    for i, m in enumerate(shown):
        x = m["play_time"] / c.div
        ax.axvline(x, color=COLORS.get(m["key"].split("_")[0], "black"), lw=0.8, ls="--")
        ax.text(x, 0.03 + 0.075 * (i % 10), " " + m["label"].replace("bought ", ""),
                transform=ax.get_xaxis_transform(), fontsize=7, va="bottom", ha="left",
                bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.8))
    for m in ms:
        if m["category"] == "earnings" and m["key"].startswith("earned_1") and m["lifetime_earned"]:
            ax.scatter([m["play_time"] / c.div], [m["lifetime_earned"]], color="black", s=18,
                       zorder=3)
            ax.annotate(f"{m['lifetime_earned']:.0e}".replace("e+0", "e"),
                        (m["play_time"] / c.div, m["lifetime_earned"]), fontsize=7,
                        xytext=(4, -10), textcoords="offset points")
    ax.set_xlabel(c.xlabel)
    ax.set_ylabel("lifetime earned (log)")
    _grid(ax)
    c.save(fig, "16_milestones.png", "Lifetime earnings with equipment milestones and decade marks")


def plot_spend(c):
    ups = c.s["upgrades"]
    rooms = [(st["end_play_time"], st["room_cost"]) for st in c.s["rooms"]
             if st["room_cost"] and st["end_play_time"] is not None]
    ev = [(u["play_time"], u["item"], u["cost"]) for u in ups] + \
         [(t, "room", cost) for t, cost in rooms]
    if not ev:
        return
    ev.sort()
    ts = [0.0] + [e[0] / c.div for e in ev]
    cats = ("roomba", "speed", "power", "room")
    cum = {k: [0.0] for k in cats}
    for _, item, cost in ev:
        for k in cats:
            cum[k].append(cum[k][-1] + (cost if k == item else 0))
    fig, (a, b) = plt.subplots(2, 1, figsize=(11, 8), sharex=True)
    a.stackplot(ts, [cum[k] for k in cats], labels=cats, colors=[COLORS[k] for k in cats],
                step="post")
    a.set_ylabel("cumulative spend")
    a.legend(loc="upper left")
    b.plot(c.t, c.col("lifetime_earned"), label="lifetime earned", color="#1f77b4")
    total = np.array([sum(cum[k][i] for k in cats) for i in range(len(ts))])
    b.step(ts, total, where="post", label="cumulative spend", color="black")
    b.set_yscale("log")
    b.set_ylabel("money (log)")
    b.set_xlabel(c.xlabel)
    b.legend(loc="upper left")
    for ax in (a, b):
        _grid(ax)
    c.save(fig, "17_spend.png", "Cumulative spend by category vs earnings")


PLOTS = [plot_money, plot_income, plot_grime, plot_grime_flow, plot_equipment, plot_costs,
         plot_touches, plot_room_durations, plot_income_spike, plot_income_vs_room_time,
         plot_upgrade_significance, plot_upgrade_value, plot_affordability_lag, plot_efficiency,
         plot_projection, plot_milestones, plot_spend]


def make_plots(summary, rows, stints, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    if len(rows) < 2:
        return []
    ctx = Ctx(summary, rows, stints, out_dir)
    for fn in PLOTS:
        try:
            fn(ctx)
        except Exception as exc:  # one bad plot must not block the rest
            plt.close("all")
            print(f"  ! {fn.__name__} failed: {exc!r}")
    return ctx.files
