# Console Roomba — Game Design Document

*Working title: **Console Roomba**. A terminal-based, idle/incremental game where an automated
roomba cleans a room full of accumulating grime, earning money to buy upgrades, more roombas,
and new rooms — all rendered in ASCII/ANSI and meant to be left running like an animated
screensaver.*

> Status: Early design. Several items are flagged **(Open Question)** and are expected to
> change once the economy/balance is prototyped. This doc should be updated as decisions
> solidify.

---

## 1. High Concept

A single roomba glyph wanders a room rendered in text, bouncing off walls and furniture while
grime slowly accumulates on the floor. Wherever it rolls over dirty tiles, it cleans them and
earns money. That money buys more roombas, roomba upgrades, and new rooms — expanding both the
simulation and the income rate. The whole thing is meant to be glanced at, not actively played:
low CPU/memory footprint, satisfying motion, minimal required input.

### Design Pillars
1. **Watchable, not demanding.** The core appeal is ambient motion — like a lava lamp or DVD
   logo screensaver. Visual clarity and smoothness of movement matter more than mechanical depth.
2. **Idle-friendly.** Progress continues (at a reduced rate) while the app isn't running.
   Players should feel comfortable minimizing/closing it without feeling punished.
3. **Lightweight.** Runs comfortably in a terminal tab in the background on modest hardware.
4. **Simple core loop, optional depth.** The MVP loop (grime → clean → earn → upgrade) must
   stand on its own. Complexity (roomba variety, obstacle effects, prestige) layers on top and
   can be trimmed if it threatens the simplicity of the core experience (see [Pivot
   Points](#13-pivot-points)).

---

## 2. Tech Stack

- **Language/library:** Python + `curses`.
  - Chosen as the fastest path to a working MVP; lightweight and ubiquitous.
  - **(Open Question / planned experiment):** benchmark against a Rust (`ratatui`) rewrite once
    the MVP is functional, if performance or distribution (single binary) becomes a concern.
- **Color:** ANSI color via `curses` color pairs where the terminal supports it, with a
  graceful monochrome fallback. Color is used functionally (grime density, UI highlighting), not
  just decoratively, so the fallback must remain legible.
- **Persistence:** local save file (JSON) written on a save interval (see
  [§8 Settings](#8-settings)) and on clean exit.

---

## 3. Core Gameplay Loop

1. Grime accumulates over time across the room's tiles (uniformly to start; see
   [§5 Grime System](#5-grime-system) for the localized-grime note).
2. The roomba(s) move around the room automatically (no direct player control of movement).
3. When a roomba occupies/passes a dirty tile, it cleans some grime from that tile and the
   player earns money proportional to grime cleaned.
4. The player spends money (via the shop menus on the Room screen) on:
   - More roombas
   - Roomba upgrades (speed, cleaning power, pathing behavior)
5. Rooms advance automatically once the room is clean enough (see [§6a](#6a-rooms)).
6. Progress continues passively; closing the app doesn't stop the clock (see
   [§7 Idle & Offline Progress](#7-idle--offline-progress)).
7. Long-term, the player works toward **prestiging** for permanent meta-bonuses (see
   [§9 Progression & Prestige](#9-progression--prestige)).

---

## 4. Movement & Simulation Model

### 4.1 Representation: Hybrid (float position + grid collision map)

- Each roomba has a **continuous (float) position and velocity vector**, advanced every
  simulation tick.
- The room/grime/obstacle layout is a simple **2D grid** (an array of cells), which keeps the
  data model, save format, and collision checks simple.
- Each render frame, the roomba's float position is rounded to the nearest grid cell for
  display (since a terminal can only draw whole character cells).
- **Why hybrid:** pure discrete (cardinal/8-way) movement looks mechanical and makes
  fractional speed upgrades awkward (needs tick-skipping). Pure continuous collision geometry is
  unnecessary complexity when the room itself is just a grid of tiles. The hybrid gets smooth,
  organic-feeling motion and clean fractional speed scaling, while keeping the underlying map a
  simple grid.
- **Terminal aspect-ratio note:** terminal character cells are typically taller than they are
  wide (commonly ~1:2 width:height). A velocity vector that's visually "diagonal" at 45° will
  look skewed unless corrected. Movement/rendering math should apply an aspect-ratio correction
  factor (e.g., scale vertical step size) so bounces and travel *look* geometrically consistent
  on screen, even though the underlying grid is uniform.
- Flagged by the designer as worth **prototyping early** before committing — the plan is to
  build a small movement-only test harness to validate how different models feel before wiring
  up the rest of the game.

### 4.2 Collision ("Bonk") Behavior

- On hitting a wall, obstacle, or another roomba: pick a **new random direction**, not a
  mirrored/reflected angle (simpler and more "organic" than a DVD-logo-style bounce).
- Two limitation rules apply to the new random direction to avoid degenerate motion:
  1. **No wall-hugging:** the new direction must angle away from the collision surface's
     normal (prevents the roomba from skimming/grazing along a wall indefinitely).
  2. **No reversal:** the new direction can't be the exact reverse of the incoming direction
     (prevents visible back-and-forth twitching in place).
- These rules apply uniformly whether the roomba bonks off a wall, furniture/obstacle, or
  another roomba sharing the room.

### 4.3 Roomba AI / Pathing

- **Base behavior (starting roomba):** pure random walk + bonk rules above. No awareness of
  dirt location. This is intentionally simple and is the most "watchable" baseline.
- **Upgrade-gated pathing:** a later upgrade introduces dirt-awareness — e.g., a weighted random
  walk that biases movement toward nearby dirtier tiles, rather than full pathfinding
  (A*/Dijkstra). This keeps the roomba's motion legible and avoids the simulation feeling
  "solved"/robotic, while still rewarding upgrade investment with visibly smarter cleaning.
- Multiple roombas can occupy the same room simultaneously (see [§6.3](#63-multiple-roombas-in-one-room)).

---

## 5. Grime System

- Each room tile has a grime level (e.g., an integer 0–N).
- Grime accumulates over time, at a rate tunable per room (later/expanded rooms may generate
  grime faster, raising both risk and income potential).
- **For MVP:** grime accumulates **uniformly** across all tiles, and grime is purely a resource
  — there's no penalty for letting it build up (no slowed roomba, no capped income, no visual
  clutter beyond the tile itself looking dirtier). This keeps the first playable loop simple.
- **(Open Question / future direction):** grime-as-tension mechanics (e.g., roomba slows in
  heavily-grimed tiles, money-per-clean caps if grime is neglected too long) are explicitly
  **not ruled out** — just deferred until the core loop and economy are validated.
- **Obstacle-localized grime (deferred but designed for):** furniture/obstacles should
  eventually cause nearby tiles to accumulate grime faster (dust collecting in corners/behind
  furniture), adding light spatial strategy and visual realism.
  - **Implementation note:** even though MVP uses uniform accumulation, the grime-update
    function should take a per-tile "accumulation modifier" parameter (defaulting to `1.0`
    everywhere) rather than hardcoding a flat rate, so localized modifiers (e.g., `1.5x` near
    obstacles) can be layered in later without reworking the grime model.
- Grime level maps to a visual density glyph/color (see [§10 Visual Style](#10-visual-style)).

---

## 6. Roombas

### 6.1 Roomba Stats (upgradeable, per roomba)
- Every roomba has its own speed and power levels, bought in the Upgrade menu; selling a roomba
  refunds half of its price plus upgrade spend.
- **Speed** — magnitude of the velocity vector; higher speed covers more tiles per tick.
- **Cleaning power** — how much grime is removed from a tile each time the roomba newly
  touches it (a tile entering its footprint), and correspondingly the money earned. The base
  value is one full visual grime level (each level is 1.0 grime wide), so **every tile a
  roomba touches is cleaned by at least one visual level**, leaving a visible "snail trail".
  Upgrades raise it until a single touch clears even max grime (6 levels). Roomba size changes
  how many tiles are touched per move, not how much each touch cleans.
- **Pathing behavior** — dirt-biased movement (§4.3), currently the Juumba's Redirect upgrade (§6.2).

### 6.2 Roomba Types
- Types live in a registry (`ROOMBA_TYPES` in `game.py`): price, speed and power multipliers, and
  the highest room level that unlocks them. Buying a roomba means picking a type in the Buy menu.
- Each type also sets its footprint size and which upgrades it can buy (`RoombaType.upgrades`); the
  Upgrade menu only lists those, and a type that can't buy an upgrade counts as "maxed" for it.
- `standard` (2x2, always available): Speed and Power upgrades.
- **Boomba** (1x1, unlocks at room 5): bursts on a timer (every 8s), cleaning an AoE around it, on top
  of its normal per-touch cleaning. Its base cleaning power can't be upgraded. Upgrades: Speed,
  **Pulse Rate** (shorter burst interval), **AoE Size** (burst radius, measured as an on-screen circle
  so it is wider than tall in cells), **AoE Strength** (grime removed per burst tile), **Collide Burst**
  (also bursts on every bounce off a wall, furniture or roomba, restarting the timer), and **Bump AoE** (needs Collide
  Burst; scales the radius of bounces off other roombas, x1.5 -> x2.0 over 3 levels).
- **Juumba** (3x3, unlocks at room 10): new headings are snapped to one of the 8 compass directions
  most of the time (`octant_bias`). Upgrades: Speed, Power, and **Redirect**, which every few seconds
  turns it towards the 8-way line of sight (stopped by walls/furniture) holding the most grime;
  further levels shorten the interval. Rooms generated once a type is unlocked keep every gap wide
  enough for the biggest unlocked type (`Game._generate_room`), so a Juumba can reach every tile.
- Types remain a [Pivot Point](#13-pivot-points) — if they add more complexity/decision-fatigue
  than they're worth relative to the "ambient, simple" pillar, they get cut in favor of more room
  upgrades/cosmetics instead.

### 6.3 Multiple Roombas in One Room
- More than one roomba **can** be active in the same room simultaneously.
- Roombas collide with each other using the same bonk/redirect rules as walls/obstacles (§4.2),
  so they visually bounce apart rather than overlapping or passing through one another.
- Each roomba cleans independently (no shared "cleaning pool"); all can earn money concurrently.

---

## 6a. Rooms

- Rooms are discrete spaces, each with its own grid, obstacle layout, and grime-generation rate.
- **Progression:** rooms are sequential levels. Every room starts at/near max grime. A **grime
  bar** at the bottom of the Room screen shows total grime (0 to every tile at max) with a
  marker at the room's **progression threshold**. The threshold starts at 15% and rises 1% per
  minute spent in the room, up to 25% (same for every room for now). When grime has stayed
  under it for 3 seconds, the next room starts automatically (rooms cost nothing). The grime
  bar shows this timer as a left-to-right color shift over the bar (glyphs unchanged, so the
  grime level and marker stay visible); it fills while under the marker and drains at 1/4 of
  the fill speed while above it, without resetting.
- **Game log:** each run writes a JSONL log to `debug/` for balancing (see README).
- **Difficulty/income:** grime regrowth starts very low and multiplies per room
  (`BASE_GRIME_RATE * RATE_GROWTH ** (room - 1)`), so each room pays more but needs more upgrades.
- The current room level persists between sessions.
- **Debug (`--debug`):** `-`/`+` change room level, `$` adds $10,000.
- Later rooms are expected to be larger and/or contain more obstacles, generating grime faster
  (more income potential, but also more tiles to manage/roombas needed).
- Room layouts: fixed to start; **randomized/alternate layouts** are an explicit Next Step
  (see [§12](#12-next-steps)).
- Obstacles (furniture) block movement/occupy tiles and are where localized extra grime
  generation will eventually apply (§5).

---

## 7. Idle & Offline Progress

- The game is a **true idle game**: simulation time continues to matter even while the app is
  closed.
- On relaunch, elapsed real-world time since last save is calculated, and grime
  accumulation/cleaning/income for that period is simulated **at a reduced rate** relative to
  live/foreground play (initial target: **10–20% of the live rate**, exact figure TBD).
- **(Open Question):** the precise offline rate — and whether it's a fixed constant, a
  player-facing setting, or something earned/increased via upgrades — is explicitly left open
  until the money economy is balanced, specifically to avoid the rate being exploitable (e.g.,
  "leave it closed for a week, come back rich" trivializing active engagement).
- A settings-screen entry for **Offline Rate %** exists for MVP (§8), but given the abuse
  concern above, it should initially function as a **visibility/tuning knob for development and
  playtesting**, not necessarily a value players can freely crank up. Whether it becomes a
  genuine player-facing setting, a read-only display, or is replaced by an upgrade-based system
  is a decision to revisit once offline-progress balance is validated.

---

## 8. Settings

MVP Settings screen includes:
- **Colors toggle** — ANSI color on/off (monochrome fallback).
- **Autosave** — on/off (and/or interval), in addition to save-on-exit.
- **Offline Rate %** — see the open-question caveat in §7.
- **Tick Rate (FPS)** — player-adjustable simulation/render tick rate, primarily as a
  performance control (lower for weaker machines/background use, higher for smoother visuals).
- **Simulation Speed multiplier** — included, but as a **developer/debug-only** option (e.g.
  gated behind a debug flag or hidden unless a debug mode is enabled), used for fast-forwarding
  time during testing/balancing. Not intended as a normal player-facing control.

---

## 9. Progression & Prestige

- Long-term structure: **prestige/reset system.**
- On prestige: **full reset** — money, unlocked rooms, and roombas/upgrades all return to
  starting state.
- In exchange, the player earns a **meta-currency** (name TBD, e.g. "Legacy Dust" — placeholder)
  based on lifetime progress (e.g., total money earned or rooms fully unlocked before
  prestiging).
- Meta-currency buys **permanent, cross-prestige bonuses** (e.g., global income multiplier,
  faster starting roomba, discounted room costs) that persist through future resets.
- **(Open Question):** full-reset vs. partial-reset (keeping some upgrades) is explicitly
  flagged by design as likely to change once there's real playtesting data on how punishing a
  full reset feels in practice.

---

## 10. Visual Style

- **Rendering:** ASCII/text glyphs on a grid, top-down perspective.
- **Color:** ANSI color pairs via `curses` where supported; monochrome glyph-density fallback
  otherwise (see below) so the game stays legible either way.
- **Grime density → glyph (and color) mapping** (draft, tune during implementation):

  | Grime level | Glyph | Suggested color (if ANSI available) |
  |---|---|---|
  | 0 (clean) | ` ` (space) | default/background |
  | 1 (light) | `.` | dim gray |
  | 2 (moderate) | `:` or `;` | gray/yellow |
  | 3 (heavy) | `*` or `+` | brown/dark yellow |
  | 4 (max) | `#` | dark red/brown, bold |

- **Roomba glyph:** a distinct, high-contrast character (e.g. `◉`/`O`/`@` depending on terminal
  Unicode support), colored distinctly from grime/wall glyphs.
- **Walls/obstacles:** distinct glyphs (e.g. `#` for walls — note: avoid reusing the same glyph
  as max-grime to prevent ambiguity; pick a different character or rely on color to disambiguate).
- **Control hint bar:** persistent single line at the bottom of the screen showing active keys
  for the current context, e.g. `[1] Buy  [2] Upgrade  [3] Manage  [O] Options  [?] Help  [Q] Quit`.

---

## 11. Game Screens & Controls

All control is keyboard-only. A persistent bottom-line control hint bar shows the active keys
for the current screen context.

### 11.1 Room (default/main view)
- Shows the active room, roomba(s), grime, obstacles, and an at-a-glance money/income readout.
- Purely observational — no direct control over roomba movement.
- Keys: `[1]` Buy, `[2]` Upgrade, `[3]` Manage (shop menus, §11.2), `[O]` Options/Settings, `[?]` Help, `[Q]` Quit.

### 11.2 Shop (overlay on the Room screen)
- Not a separate screen: the bottom bar always shows ` [1] Buy  [2] Upgrade  [3] Manage `.
  A label turns green while something in that menu is affordable (Buy / Upgrade), with a short
  gold flicker the moment it becomes affordable.
- `1` / `2` / `3` open a menu (the same number closes it, another number switches; `Esc` also
  closes). It is a short vertical list above the grime bar: the hovered row is always in the
  center, rows scroll in from the top/bottom, affordable rows are green, and a one-line
  description sits under the hovered row. `Up/Down` (or `W/S`) move, `Enter` confirms.
- **Buy:** pick a roomba type; locked types show the room that unlocks them.
- **Upgrade:** `Left/Right` (or `A/D`) pick an owned roomba (highlighted on the map), `Up/Down`
  pick one of its upgrades.
- **Manage:** `Left/Right` pick an owned roomba, `Up/Down` pick an action. Currently only Sell
  (refunds half of everything spent on that roomba; the last roomba can't be sold).

### 11.3 Settings
- Keyboard-navigable list of toggles/values (see §8).
- `Esc`/`Backspace` to return.

### 11.4 Help
- Static reference: full key list plus a short explanation of the current/overall gameplay.
- Given the persistent control-hint bar already surfaces active keys contextually, Help's role
  is scoped down to a **secondary, low-maintenance reference screen** (full key list + brief
  "how this works" blurb) rather than a primary onboarding tool — cheap to build, so kept in
  MVP, but intentionally lightweight.
- `[?]` toggles it from anywhere; `Esc`/`Backspace`/`?` again to return.

---

## 12. MVP Scope

The MVP is deliberately narrow:
1. A single room that slowly builds up grime (uniform accumulation, no localized/obstacle
   effects yet, though the code should leave room for them — see §5).
2. A single roomba that:
   - Moves automatically using the hybrid float-position/grid-collision model (§4.1).
   - Bonks off walls using random-redirect-with-limitations (§4.2).
   - Cleans grime it passes over, earning money.
3. A functional Shop screen to spend money (even if only on a couple of early upgrades/a second
   roomba to start validating the loop).
4. Room screen + Shop screen + Settings screen + Help screen, keyboard-navigable, with the
   persistent control hint bar.
5. Save/load persistence, including reduced-rate offline progress calculation on relaunch.
6. ANSI color support with monochrome fallback.

## 12a. Next Steps (Post-MVP)
- Alternate/randomized room layouts.
- Multiple roomba types (distinct stat profiles), in addition to per-roomba upgrades.
- Multiple rooms, advancing automatically, with increasing size/obstacle density/grime-generation
  rate.
- Dirt-seeking pathing upgrade (§4.3).
- Obstacle-localized grime accumulation (§5).
- Nailing down the full progression curve: what paces the player from "first room" through
  "multiple rooms + prestige," including number-balance for roomba costs and upgrade costs.
- Revisit offline-rate balance (§7) and prestige reset scope (§9) once there's real data.

---

## 13. Pivot Points

- **Multiple roomba types:** if this starts to distract from the core simplistic, ambient feel
  of the game, cut it entirely. Pivot the "variety" budget into more room upgrades and cosmetic
  improvements instead (e.g., themed rooms, roomba skins/colors, ambient visual flourishes)
  rather than mechanical roomba variety.
- **Movement model:** the hybrid float/grid model (§4.1) is the current plan, but the designer
  wants to prototype it early (small movement-only test) before committing, specifically to
  compare how discrete-grid vs. hybrid motion *feels* in a real terminal.
- **Grime tension mechanics:** currently out of scope (grime is a pure resource for MVP), but
  not rejected — revisit once the base loop and economy are proven out.
- **Offline-progress rate & prestige reset scope:** both explicitly called out as likely to
  change once real playtesting/economy-balancing data exists.

---

## 14. Open Design Questions (tracking list)

- [ ] Exact offline-progress rate (%) and whether/how players can influence it.
- [ ] Whether the Settings "Offline Rate %" entry ends up player-facing, read-only, or removed
      in favor of an upgrade-based system.
- [ ] Final prestige reset scope (full vs. partial).
- [ ] Discrete-grid vs. hybrid movement feel, pending a small prototype.
- [ ] Shop categorization/navigation structure (tabs vs. flat list) — deferred to
      implementation.
- [ ] Meta-currency name/theme for prestige.
- [ ] Exact cost-scaling formulas for roombas/upgrades/rooms (full progression curve).
- [ ] Whether grime-tension and obstacle-localized grime ship together post-MVP or separately.
