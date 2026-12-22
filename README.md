# Console Roomba

A terminal idle game: a roomba wanders a grimy room, cleans what it rolls over, and earns
money for upgrades and more roombas. Leave it running like a screensaver. See
[GAME_DESIGN.md](GAME_DESIGN.md) for the design.

## Run

Requires Python 3.8+ and a terminal of at least 63x23 (on Windows: `pip install windows-curses`).

```
python3 -m console_roomba
```

### Install the `console_roomba` command

Editable install into a private venv, linked into `~/.local/bin` (must be on your `PATH`):

```
python3 -m venv ~/.local/share/console_roomba/venv
~/.local/share/console_roomba/venv/bin/pip install -e .
ln -sf ~/.local/share/console_roomba/venv/bin/console_roomba ~/.local/bin/console_roomba
```

Then run `console_roomba` from anywhere. Code changes in this folder take effect immediately.
(`pipx install -e .` does the same thing if you use pipx.)

Options: `--save-path FILE`, `--reset` (delete the save), `--debug` (adds a sim-speed setting and the debug keys below),
`--log-dir DIR` (game log location, default `debug/` in the project), `--no-log`.

## Simulations (balance baselines)

`console_roomba --sim 1 [--seed N] [--size W H] [--vis]` runs a headless, UI-free simulation (no terminal, save file
or curses needed) with a 0-100% progress bar. **Sim 1 (naive)** runs one game-hour at full speed. Each 0.05s tick
it buys everything affordable, in the order new roomba > speed > power. Rooms advance on their own. Defaults: seed 1, room
131x50 (limits 16-160 x 8-50). The same seed and size always give identical game data (only the `wall` and
`session_t` timestamps in the log differ). The log is written to `--log-dir` as
`sim1_seed<N>_wh<W>-<H>_session_<timestamp>.jsonl`, and its `session_start` has a `sim` block with the
parameters. `--vis` swaps the progress bar for a live preview of the room (the game's own renderer plus a
progress row; needs a terminal big enough for the room, `Q` aborts and leaves a partial log). The preview
redraws ~25 times per real second, so at sim speed it plays as a fast-forward. Watching never changes the
results. Analyse it with [`dev_tools/`](dev_tools/README.md). Code: `console_roomba/sim.py`.

## Keys

| Screen | Keys |
|---|---|
| Room | `1` Buy, `2` Upgrade, `3` Manage (shop menus), `O` Options, `?` Help, `Q` Quit |
| Room (`--debug`) | `R` generate a new room sized to the current terminal (keeps money/upgrades); `-`/`+` go down/up one room level (fresh room); `$` add $10,000 |
| Shop menu (open) | Up/Down (or `W`/`S`) select, Left/Right (or `A`/`D`) pick the roomba in Upgrade/Manage, `Enter` confirm, same number or `Esc` close |
| Options | Up/Down select, Left/Right/`Enter` change, `Esc` back |
| Help | `?` or `Esc` back |

## Layout

- `console_roomba/game.py` – headless simulation, economy, offline progress, (de)serialization
- `console_roomba/save.py` – atomic JSON save/load (default `~/.local/share/console_roomba/save.json`)
- `console_roomba/ui.py` – curses screens (Room with the shop overlay, Options, Help); `console_roomba/shop.py` –
  what the Buy / Upgrade / Manage menus list; `main.py` – entry point

## Game log

Every run writes `debug/session_<timestamp>.jsonl` (see `console_roomba/gamelog.py`) for balancing and
analysis: one JSON object per line. `session_start` holds all balance constants, settings and the offline
report; `snapshot` (every 15 game-seconds) holds time, time in level, money, income, grime total/fraction,
grime level histogram, threshold, regrowth, upgrade levels, next costs and time-to-afford, cumulative
counters, the current room's summary, and `interval` rates (earned/cleaned/regrown/net grime per second,
grime delta, touch rate, dirty-touch ratio). Events: `purchase`, `threshold_reached`, `room_advance`
(full summary of the finished room: time, earnings, lowest grime reached, when it became clearable,
purchases made in it), `room_new`, `debug_cash`, `session_end`. `debug_used` marks runs where debug keys
were used; debug money is kept out of `lifetime_earned`.

Analyse logs for balancing with the scripts in [`dev_tools/`](dev_tools/README.md).

## Tests

```
python3 -m unittest discover -s tests
```

## Tuning notes

All balance constants (costs, speeds, grime rate, offline rate/cap) are at the top of `game.py`.
Room progression: every room starts at/near max grime. The bar at the bottom of the Room screen
shows total grime, with a `|` marking the room's progression threshold (`progress_threshold`: starts
at 15% and rises 1% per minute spent in the room, up to 25%; same for every room). Rooms are free and
advance automatically: once grime has been under the marker for `ADVANCE_SECONDS` (3s) the next room
starts. The bar shows that timer as a left-to-right color shift (same glyphs, so grime level and
marker stay readable); it fills at full speed while under the marker and drains at `ADVANCE_DRAIN`
(1/4) of that speed otherwise, never snapping back. New rooms are sized to the current terminal.
Regrowth is `BASE_GRIME_RATE * RATE_GROWTH ** (room - 1)` per tile per second, so each room pays
more but needs more upgrades (run `--sim 1` / `--sim 2` to see how far a policy gets in a game-hour).
The current room level and time spent in it are saved.

Roomba size is set per type in `ROOMBA_TYPES` (standard: `ROOMBA_W` x `ROOMBA_H`, currently 2x2;
Boomba 1x1, Juumba 3x3). Terminal cells are about twice as tall as wide, so 4x2 looks square.
Generated rooms keep every gap wide enough for the biggest unlocked type to reach every tile.

Cleaning is per touch: each tile that newly enters a roomba's footprint loses `power` grime
(at least 1.0 = one visual grime level, so every touched tile gets visibly cleaner). Speed and power
levels belong to each roomba (price 25 x 1.6^level and 30 x 2.4^level per roomba), and roomba types
(`ROOMBA_TYPES`: price/speed/power multipliers, unlocked by the highest room reached) scale them.
Types also pick which upgrades they offer: the Boomba (room 5) bursts an AoE on a timer
(upgrades: pulse rate, AoE size, AoE strength, a Collide Burst that also bursts on bounces, and Bump AoE,
a x1.5 -> x2.0 radius multiplier for bounces off other roombas; its base power is fixed), and the
Juumba (room 10) is a 3x3 that prefers 8-way travel and can buy Redirect, which periodically turns it
towards the dirtiest line of sight.
Selling returns `SELL_REFUND` (50%) of what was spent on that roomba. Power
upgrades raise the clean per touch; speed upgrades touch more tiles per second. Steady-state income is capped by how fast
the room regrows grime (room regrowth x open tiles), so bigger rooms support more roombas.
Regrowth also controls how long trails last.

New games and `R` size the room to the terminal; saves keep the room they were made with.
Offline progress is a statistical fast-forward at the configured rate (default 15%, max 20%),
capped at 8 hours of away time.
