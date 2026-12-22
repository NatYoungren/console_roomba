"""Entry point: load/create a save, apply offline progress, run the curses UI."""

import argparse
import curses
import locale
import os
import shutil
import sys

from . import sim
from .game import Game, fmt_money, room_size_for_terminal
from .gamelog import GameLogger, default_log_dir
from .save import default_save_path, load_game
from .ui import App


def format_duration(seconds):
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m}m"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"


def build_game(save_path):
    """Returns (game, note, offline) where `offline` describes offline progress or is None."""
    game, elapsed, note = load_game(save_path)
    if game is None:
        size = shutil.get_terminal_size()
        width, height = room_size_for_terminal(size.columns, size.lines)
        return Game(width=width, height=height), note, None
    offline = None
    if elapsed >= 30:
        earned, effective = game.simulate_offline(elapsed)
        offline = {"elapsed": elapsed, "earned": earned, "effective": effective}
        note = (f"Welcome back! Away {format_duration(elapsed)}, "
                f"earned {fmt_money(earned)} while you were gone.")
    return game, note, offline


def run_simulation(args, parser):
    """Headless scripted run (see sim.py). Never touches the save file or curses."""
    size = tuple(args.size) if args.size else sim.DEFAULT_SIZE
    seed = args.seed if args.seed is not None else sim.DEFAULT_SEED
    try:
        sim.validate_size(*size)
    except ValueError as exc:
        parser.error(str(exc))
    if args.vis and not (sys.stdin.isatty() and sys.stdout.isatty()):
        parser.error("--vis needs an interactive terminal")
    print(f"sim {args.sim}: seed {seed}, room {size[0]}x{size[1]}, "
          f"{format_duration(sim.SIM_DURATION)} of game time")
    log_dir = None if args.no_log else args.log_dir
    run = sim.SIMS[args.sim]
    bar = sim.ProgressBar()
    try:
        if args.vis:
            from .simvis import SimView

            locale.setlocale(locale.LC_ALL, "")

            def watched(scr):
                label = f"SIM {args.sim} seed {seed}"
                view = SimView(scr, label, sim.SIM_DURATION)
                return run(seed=seed, size=size, log_dir=log_dir, watch=view)

            result = curses.wrapper(watched)
        else:
            result = run(seed=seed, size=size, log_dir=log_dir, progress=bar.update)
    except KeyboardInterrupt:
        bar.finish()
        print("interrupted")
        return 130
    bar.finish()
    g = result["game"]
    if result["aborted"]:
        status = (f"aborted at {format_duration(g.play_time)} of "
                  f"{format_duration(result['duration'])} (partial run, not a baseline)")
    else:
        status = "finished"
    print(f"{status}: room {g.room_level}, earned {fmt_money(g.lifetime_earned)}, "
          f"{len(g.roombas)} roombas, speed levels {sum(r.speed_level for r in g.roombas)}, "
          f"power levels {sum(r.power_level for r in g.roombas)}, "
          f"{result['purchases']} purchases")
    if result["log_error"]:
        print(f"game log failed: {result['log_error']}", file=sys.stderr)
    elif result["log_path"]:
        print(f"log: {result['log_path']}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="console_roomba",
                                     description="A terminal idle game about a roomba.")
    parser.add_argument("--save-path", default=default_save_path(), help="save file location")
    parser.add_argument("--reset", action="store_true", help="delete the existing save and start fresh")
    parser.add_argument("--debug", action="store_true", help="enable debug options (simulation speed)")
    parser.add_argument("--log-dir", default=default_log_dir(),
                        help="directory for balancing/analysis game logs (default: ./debug in the project)")
    parser.add_argument("--no-log", action="store_true", help="don't write a game log")
    parser.add_argument("--sim", type=int, choices=sorted(sim.SIMS), metavar="N",
                        help="run headless simulation N instead of the game (1 = naive baseline: buy "
                             "everything affordable; 2 = upgrades in a fixed order; "
                             "both run 1 game-hour)")
    parser.add_argument("--seed", type=int, help="RNG seed for --sim (default: %d)" % sim.DEFAULT_SEED)
    parser.add_argument("--size", type=int, nargs=2, metavar=("W", "H"),
                        help="room size for --sim (default: %dx%d)" % sim.DEFAULT_SIZE)
    parser.add_argument("--vis", action="store_true",
                        help="with --sim: watch the game live instead of showing a progress bar "
                             "(needs a terminal big enough for the room; Q aborts)")
    args = parser.parse_args(argv)

    if args.sim is None:
        if args.seed is not None or args.size is not None or args.vis:
            parser.error("--seed, --size and --vis only apply with --sim")
    else:
        return run_simulation(args, parser)
    if not sys.stdout.isatty():
        parser.error("console_roomba needs an interactive terminal")
    if args.reset and os.path.exists(args.save_path):
        os.remove(args.save_path)

    locale.setlocale(locale.LC_ALL, "")  # lets curses draw Unicode glyphs
    game, note, offline = build_game(args.save_path)
    logger = None
    if not args.no_log:
        logger = GameLogger(game, args.log_dir, debug=args.debug, offline=offline)
        logger.start()
        if logger.error:
            note = f"Game log disabled: {logger.error}"
    try:
        curses.wrapper(lambda scr: App(scr, game, args.save_path, args.debug, note, logger).run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
