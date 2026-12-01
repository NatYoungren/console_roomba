"""Headless game model: room, grime, roombas, economy, offline progress.

Nothing in here touches curses, so it can be tested and fast-forwarded freely.
"""

import math
import random
from dataclasses import dataclass

# --- Roomba footprint (cells). Change freely, e.g. 1x1 to revert. -------------
# Terminal cells are ~2x taller than wide, so 4x2 looks square on screen.
ROOMBA_W = 2
ROOMBA_H = 2

# --- Room layout (grid includes the surrounding wall ring) -------------------
ROOM_W = 62
ROOM_H = 20
MIN_ROOM_W, MAX_ROOM_W = 16, 160
MIN_ROOM_H, MAX_ROOM_H = 8, 50
# Terminal rows/cols not available to the room: header (2) + grime bar (1) + hint bar (1),
# right edge (1).
UI_ROWS = 4
UI_COLS = 1
TARGET_COVERAGE = 0.10      # fraction of a generated room covered by furniture
# (x, y, w, h) furniture rectangles for the default (non-generated) room.
OBSTACLES = [
    (6, 3, 12, 3),    # couch
    (44, 3, 12, 5),   # bed
    (26, 8, 8, 4),    # table
    (20, 15, 3, 2),   # plant
    (48, 15, 10, 2),  # shelf
    (4, 11, 2, 5),    # tv stand
]

# --- Grime ---------------------------------------------------------------------
MAX_GRIME = 4.0
BASE_GRIME_RATE = 0.003     # room 1 regrowth, grime units per tile per second
RATE_GROWTH = 1.20          # regrowth multiplier for each further room
VALUE_PER_GRIME = 0.25      # money earned per unit of grime cleaned
START_GRIME = (3.6, 4.0)    # every room starts at/near max grime

# --- Room progression ------------------------------------------------------------
# The next room unlocks once the current room's grime is below a threshold (a fraction of
# the grime bar). It starts at THRESHOLD_START and rises by THRESHOLD_PER_MINUTE for every
# minute spent in the room, up to THRESHOLD_MAX, so a room can always be finished eventually.
MAX_ROOM_LEVEL = 50
THRESHOLD_START = 0.15
THRESHOLD_PER_MINUTE = 0.01
THRESHOLD_MAX = 0.25
# Buying the next room is cheap on purpose: the grime threshold is the real gate.
ROOM_COST_BASE = 40
ROOM_COST_GROWTH = 1.2
# Grime at or above GRIME_LEVEL_THRESHOLDS[i] displays as level i + 1 (0 = clean).
# Each visual level is exactly 1.0 grime wide (the top one is narrower), so removing
# >= 1.0 grime from a dirty tile always lowers it by at least one visual level.
GRIME_LEVEL_THRESHOLDS = (0.2, 1.2, 2.2, 3.2)
MIN_CLEAN_PER_TOUCH = 1.0

# --- Movement ------------------------------------------------------------------
SIM_STEP = 0.05             # fixed physics step (seconds)
ASPECT = 0.5                # terminal cells are ~2x taller than wide
MIN_WALL_ANGLE = 0.3        # min sin(angle) between new heading and wall plane
REVERSAL_DOT = -0.95        # reject headings this close to straight back

# --- Upgrades / economy ----------------------------------------------------------
BASE_SPEED = 3.0            # cells per second (horizontal)
SPEED_STEP = 0.5
SPEED_MAX_LEVEL = 15
# Cleaning power = grime removed from each tile the moment a roomba touches it (a tile
# "touch" is a tile newly entering its footprint). Never below MIN_CLEAN_PER_TOUCH, so every
# touched tile loses at least one visual level, leaving a visible trail. Max level removes
# MAX_GRIME in a single touch.
BASE_POWER = MIN_CLEAN_PER_TOUCH
POWER_STEP = 0.5
POWER_MAX_LEVEL = 6
MAX_ROOMBAS = 8

ROOMBA, SPEED, POWER, ROOM = "roomba", "speed", "power", "room"

# --- Offline progress ------------------------------------------------------------
OFFLINE_CAP_SECONDS = 8 * 3600
OFFLINE_STEP = 30.0

FLOOR, WALL, OBSTACLE = 0, 1, 2


def clamp(value, lo, hi):
    return max(lo, min(hi, value))


def _num(value, default):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return default
    return value


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("invalid number in save")
    return value


@dataclass
class Settings:
    colors: bool = True
    autosave: bool = True
    autosave_interval: int = 60
    offline_rate: int = 15      # percent of live rate
    fps: int = 20
    sim_speed: int = 1          # debug only

    def to_dict(self):
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, data):
        s = cls()
        if not isinstance(data, dict):
            return s
        s.colors = bool(data.get("colors", s.colors))
        s.autosave = bool(data.get("autosave", s.autosave))
        s.autosave_interval = int(clamp(_num(data.get("autosave_interval"), s.autosave_interval), 10, 3600))
        s.offline_rate = int(clamp(_num(data.get("offline_rate"), s.offline_rate), 0, 20))
        s.fps = int(clamp(_num(data.get("fps"), s.fps), 5, 60))
        s.sim_speed = int(clamp(_num(data.get("sim_speed"), s.sim_speed), 1, 100))
        return s


@dataclass
class Roomba:
    x: float
    y: float
    angle: float  # heading in "visual" space (radians, +y is down the screen)

    @property
    def heading(self):
        return math.cos(self.angle), math.sin(self.angle)


class Room:
    def __init__(self, width=ROOM_W, height=ROOM_H, obstacles=OBSTACLES,
                 grime_rate=BASE_GRIME_RATE):
        self.width = width
        self.height = height
        self.grime_rate = grime_rate
        self.obstacles = [tuple(o) for o in obstacles]
        self.kind = [[FLOOR] * width for _ in range(height)]
        for x in range(width):
            self.kind[0][x] = self.kind[height - 1][x] = WALL
        for y in range(height):
            self.kind[y][0] = self.kind[y][width - 1] = WALL
        for ox, oy, ow, oh in self.obstacles:
            for y in range(oy, oy + oh):
                for x in range(ox, ox + ow):
                    self.kind[y][x] = OBSTACLE
        self.grime = [[0.0] * width for _ in range(height)]
        # Per-tile accumulation modifier; 1.0 everywhere for now so obstacle-localized
        # grime can be layered in later without touching the grime model.
        self.modifier = [[1.0] * width for _ in range(height)]
        self.open_cells = [(x, y) for y in range(height) for x in range(width)
                           if self.kind[y][x] == FLOOR]

    def is_solid(self, cx, cy):
        if not (0 <= cx < self.width and 0 <= cy < self.height):
            return True
        return self.kind[cy][cx] != FLOOR

    def accumulate(self, dt):
        """Regrow grime on every open tile. Returns the total actually added."""
        add = self.grime_rate * dt
        added = 0.0
        for x, y in self.open_cells:
            old = self.grime[y][x]
            g = old + add * self.modifier[y][x]
            if g > MAX_GRIME:
                g = MAX_GRIME
            self.grime[y][x] = g
            added += g - old
        return added

    def total_grime(self):
        return sum(self.grime[y][x] for x, y in self.open_cells)

    def to_dict(self):
        return {"width": self.width, "height": self.height,
                "obstacles": [list(o) for o in self.obstacles]}

    @classmethod
    def from_dict(cls, data):
        """Raises ValueError/KeyError/TypeError on malformed or out-of-range data."""
        width, height = _int(data["width"]), _int(data["height"])
        if not (MIN_ROOM_W <= width <= MAX_ROOM_W and MIN_ROOM_H <= height <= MAX_ROOM_H):
            raise ValueError("room size out of range")
        raw = data["obstacles"]
        if not isinstance(raw, list) or len(raw) > 1000:
            raise ValueError("bad obstacle list")
        obstacles = []
        for entry in raw:
            if not isinstance(entry, (list, tuple)) or len(entry) != 4:
                raise ValueError("bad obstacle")
            x, y, w, h = (_int(v) for v in entry)
            if x < 1 or y < 1 or w < 1 or h < 1 or x + w > width - 1 or y + h > height - 1:
                raise ValueError("obstacle out of bounds")
            obstacles.append((x, y, w, h))
        return cls(width, height, obstacles)


def _int(value):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("expected an integer")
    return value


def room_size_for_terminal(cols, rows):
    """Room dimensions (including walls) that fit a terminal of `cols` x `rows`."""
    return (int(clamp(cols - UI_COLS, MIN_ROOM_W, MAX_ROOM_W)),
            int(clamp(rows - UI_ROWS, MIN_ROOM_H, MAX_ROOM_H)))


def generate_obstacles(width, height, rng, clearance):
    """Random furniture. Every gap between pieces, and between pieces and walls, is at
    least `clearance` cells wide, so a roomba that fits the clearance can reach every tile.
    """
    max_w = max(2, min(12, (width - 2) // 5))
    max_h = max(2, min(6, (height - 2) // 4))
    target = TARGET_COVERAGE * (width - 2) * (height - 2)
    placed, covered = [], 0
    for _ in range(300):
        if covered >= target:
            break
        w, h = rng.randint(2, max_w), rng.randint(2, max_h)
        lo_x, hi_x = 1 + clearance, width - 1 - clearance - w
        lo_y, hi_y = 1 + clearance, height - 1 - clearance - h
        if hi_x < lo_x or hi_y < lo_y:
            continue
        x, y = rng.randint(lo_x, hi_x), rng.randint(lo_y, hi_y)
        if any(x < ox + ow + clearance and ox < x + w + clearance and
               y < oy + oh + clearance and oy < y + h + clearance
               for ox, oy, ow, oh in placed):
            continue
        placed.append((x, y, w, h))
        covered += w * h
    return placed


def grime_rate_for_level(level):
    return BASE_GRIME_RATE * RATE_GROWTH ** (level - 1)


def progress_threshold(level_time):
    """Grime fraction (0..1) a room must drop below to unlock the next one, after
    `level_time` seconds spent in it."""
    return min(THRESHOLD_MAX, THRESHOLD_START + THRESHOLD_PER_MINUTE * level_time / 60.0)


def grime_level(grime):
    """Visual grime level 0..4 for a grime amount."""
    return sum(grime >= t for t in GRIME_LEVEL_THRESHOLDS)


def cell_of(x, y):
    return int(math.floor(x + 0.5)), int(math.floor(y + 0.5))


def fmt_money(value):
    if value < 1_000_000:
        return f"${value:,.0f}"
    for suffix, scale in (("T", 1e12), ("B", 1e9), ("M", 1e6)):
        if value >= scale:
            return f"${value / scale:.2f}{suffix}"
    return f"${value:,.0f}"


class Game:
    def __init__(self, seed=None, settings=None, width=None, height=None, room=None):
        """`room` wins; else a generated room if width/height are given; else the default room."""
        self.rng = random.Random(seed)
        self.settings = settings or Settings()
        self.roomba_w, self.roomba_h = ROOMBA_W, ROOMBA_H
        if room is not None:
            self.room = room
        elif width is not None and height is not None:
            self.room = self._generate_room(width, height)
        else:
            self.room = Room() # TODO: Remove default room.
        self.roombas = []
        self.money = 0.0
        self.lifetime_earned = 0.0
        self.levels = {SPEED: 0, POWER: 0}
        self.room_level = 1
        self.income_per_sec = 0.0
        self.play_time = 0.0
        self.level_time = 0.0       # seconds spent in the current room (drives the threshold)
        # Cumulative counters; only read by snapshot() for the game log.
        self.grime_cleaned = self.grime_regrown = 0.0
        self.touches = self.touches_dirty = 0
        self.debug_money = 0.0
        self.debug_used = False     # a debug key changed money or room level this session
        self.on_event = None        # optional callback(name, data), used by the game log
        self.room.grime_rate = grime_rate_for_level(self.room_level)
        self._randomize_grime()
        self._reset_level_stats()
        self.spawn_roomba()

    def _emit(self, name, **data):
        if self.on_event:
            self.on_event(name, data)

    def _reset_level_stats(self):
        self.level_time = 0.0
        self.level_stats = {
            "earned_start": self.lifetime_earned, "cleaned_start": self.grime_cleaned,
            "regrown_start": self.grime_regrown, "touches_start": self.touches,
            "min_grime_fraction": self.grime_fraction(), "eligible_at": None,
            "eligible_time": 0.0, "purchases": [],
        }

    def _track_level(self, dt):
        """Per-room bookkeeping for the log: lowest grime reached and when the room became
        clearable."""
        st = self.level_stats
        frac = self.grime_fraction()
        st["min_grime_fraction"] = min(st["min_grime_fraction"], frac)
        if self.can_advance():
            st["eligible_time"] += dt
            if st["eligible_at"] is None:
                st["eligible_at"] = self.level_time
                self._emit("threshold_reached", threshold=self.threshold)

    def level_summary(self):
        """What happened in the current room so far (the log stores this per room)."""
        st = self.level_stats
        return {
            "room_level": self.room_level, "time_in_level": self.level_time,
            "earned": self.lifetime_earned - st["earned_start"],
            "grime_cleaned": self.grime_cleaned - st["cleaned_start"],
            "grime_regrown": self.grime_regrown - st["regrown_start"],
            "touches": self.touches - st["touches_start"],
            "min_grime_fraction": st["min_grime_fraction"],
            "grime_fraction": self.grime_fraction(), "threshold": self.threshold,
            "eligible_at": st["eligible_at"], "eligible_time": st["eligible_time"],
            "purchases": list(st["purchases"]),
        }

    def debug_add_money(self, amount):
        """Debug cheat. Kept out of lifetime_earned so income stats stay honest."""
        self.money += amount
        self.debug_money += amount
        self.debug_used = True
        self._emit("debug_cash", amount=amount)

    def snapshot(self):
        """Full state + cumulative counters for the game log."""
        room = self.room
        cells = len(room.open_cells)
        hist = [0] * (len(GRIME_LEVEL_THRESHOLDS) + 1)
        for x, y in room.open_cells:
            hist[grime_level(room.grime[y][x])] += 1
        income = self.income_per_sec
        costs, eta = {}, {}
        for key in (ROOMBA, SPEED, POWER, ROOM):
            if self.is_maxed(key):
                costs[key] = eta[key] = None
            else:
                costs[key] = self.cost(key)
                gap = max(0.0, costs[key] - self.money)
                eta[key] = round(gap / income, 1) if income > 0 else None
        return {
            "play_time": self.play_time, "level_time": self.level_time,
            "room_level": self.room_level, "money": self.money,
            "lifetime_earned": self.lifetime_earned, "debug_money": self.debug_money,
            "income_per_sec": income,
            "grime_total": room.total_grime(), "grime_fraction": self.grime_fraction(),
            "grime_mean_per_tile": room.total_grime() / cells,
            "grime_level_tiles": hist, "open_tiles": cells,
            "threshold": self.threshold, "can_advance": self.can_advance(),
            "regrowth_rate": room.grime_rate,
            "regrowth_per_sec_total": room.grime_rate * cells,
            "roombas": len(self.roombas), "speed_level": self.levels[SPEED],
            "power_level": self.levels[POWER], "speed": self.speed, "power": self.power,
            "touch_rate_est": self.touch_rate() * len(self.roombas),
            "next_cost": costs, "afford_eta_s": eta,
            "counters": {"grime_cleaned": self.grime_cleaned,
                         "grime_regrown": self.grime_regrown,
                         "touches": self.touches, "touches_dirty": self.touches_dirty},
            "level": self.level_summary(),
        }

    def _generate_room(self, width, height):
        width = int(clamp(width, MIN_ROOM_W, MAX_ROOM_W))
        height = int(clamp(height, MIN_ROOM_H, MAX_ROOM_H))
        clearance = max(self.roomba_w, self.roomba_h) + 1
        return Room(width, height, generate_obstacles(width, height, self.rng, clearance))

    def _randomize_grime(self):
        lo, hi = START_GRIME
        for x, y in self.room.open_cells:
            self.room.grime[y][x] = self.rng.uniform(lo, hi)

    def grime_fraction(self):
        """Current room's grime as a fraction (0..1) of every tile at max grime."""
        return self.room.total_grime() / (len(self.room.open_cells) * MAX_GRIME)

    @property
    def threshold(self):
        return progress_threshold(self.level_time)

    def can_advance(self):
        return self.room_level < MAX_ROOM_LEVEL and self.grime_fraction() < self.threshold

    def new_room(self, width, height, cause="debug"):
        """Replace the room with a freshly generated, grimy one at the current room level.
        Money and upgrades are kept; existing roombas are re-placed in the new room."""
        if cause == "debug":
            self.debug_used = True
        count = len(self.roombas)
        self.room = self._generate_room(width, height)
        self.room.grime_rate = grime_rate_for_level(self.room_level)
        self._randomize_grime()
        self._reset_level_stats()
        self.roombas = []
        for _ in range(max(1, count)):
            if not self.spawn_roomba():
                break
        self._emit("room_new", cause=cause, room_level=self.room_level,
                   width=self.room.width, height=self.room.height,
                   open_tiles=len(self.room.open_cells), obstacles=len(self.room.obstacles),
                   regrowth_rate=self.room.grime_rate, grime_fraction=self.grime_fraction())

    # --- stats & shop -------------------------------------------------------------
    @property
    def speed(self):
        return BASE_SPEED + SPEED_STEP * self.levels[SPEED]

    @property
    def power(self):
        return BASE_POWER + POWER_STEP * self.levels[POWER]

    def level(self, key):
        if key == ROOM:
            return self.room_level
        return len(self.roombas) if key == ROOMBA else self.levels[key]

    def max_level(self, key):
        return {ROOMBA: MAX_ROOMBAS, SPEED: SPEED_MAX_LEVEL, POWER: POWER_MAX_LEVEL,
                ROOM: MAX_ROOM_LEVEL}[key]

    def set_room_level(self, level, width=None, height=None, cause="debug"):
        """Jump to room `level` and start a fresh room there."""
        self.room_level = int(clamp(level, 1, MAX_ROOM_LEVEL))
        self.new_room(width or self.room.width, height or self.room.height, cause)

    def is_maxed(self, key):
        return self.level(key) >= self.max_level(key)

    def cost(self, key):
        if key == ROOM:
            return round(ROOM_COST_BASE * ROOM_COST_GROWTH ** (self.room_level - 1))
        if key == ROOMBA:
            return round(100 * 2.4 ** (len(self.roombas) - 1))
        base, growth = {SPEED: (25, 1.6), POWER: (30, 2.4)}[key]
        return round(base * growth ** self.levels[key])

    def buy(self, key, room_size=None):
        """Attempt a purchase. Returns (success, message). `room_size` is the (width, height)
        for a newly bought room (defaults to the current room's size)."""
        if self.is_maxed(key):
            return False, "Already at max."
        if key == ROOM and not self.can_advance():
            return False, "Clean this room past the marker on the grime bar first."
        cost = self.cost(key)
        if self.money < cost:
            return False, f"Need {fmt_money(cost)}."
        if key == ROOM:
            self.money -= cost
            self._emit("room_advance", cost=cost, summary=self.level_summary())
            self.set_room_level(self.room_level + 1, *(room_size or (None, None)),
                                cause="purchase")
            return True, f"Welcome to room {self.room_level}!"
        if key == ROOMBA:
            if not self.spawn_roomba():
                return False, "No room to place a roomba."
        else:
            self.levels[key] += 1
        self.money -= cost
        self.level_stats["purchases"].append(
            {"item": key, "level": self.level(key), "cost": cost, "at": self.level_time})
        self._emit("purchase", item=key, level=self.level(key), cost=cost)
        return True, "Purchased!"

    # --- roombas ---------------------------------------------------------------------
    def footprint(self, r):
        """Grid cells covered by roomba `r` (its x/y is the footprint's top-left corner)."""
        ax, ay = cell_of(r.x, r.y)
        return [(cx, cy) for cy in range(ay, ay + self.roomba_h)
                for cx in range(ax, ax + self.roomba_w)]

    def _fits(self, anchor, me=None):
        """True if a roomba with its top-left at `anchor` is on open floor and overlaps no other."""
        ax, ay = anchor
        w, h = self.roomba_w, self.roomba_h
        for cy in range(ay, ay + h):
            for cx in range(ax, ax + w):
                if self.room.is_solid(cx, cy):
                    return False
        for o in self.roombas:
            if o is me:
                continue
            ox, oy = cell_of(o.x, o.y)
            if ax < ox + w and ox < ax + w and ay < oy + h and oy < ay + h:
                return False
        return True

    def spawn_roomba(self):
        free = [c for c in self.room.open_cells if self._fits(c)]
        if not free:
            return False
        x, y = self.rng.choice(free)
        self.roombas.append(Roomba(float(x), float(y), self.rng.uniform(0, 2 * math.pi)))
        for cx, cy in self._cells_at((x, y)):
            self._touch(cx, cy, pay=False)  # placing a roomba cleans under it, but earns nothing
        return True

    def _pick_heading(self, incoming, normal):
        """Random heading that leaves the surface and isn't a straight reversal."""
        nx, ny = normal
        ix, iy = incoming
        for _ in range(64):
            a = self.rng.uniform(0, 2 * math.pi)
            vx, vy = math.cos(a), math.sin(a)
            if vx * nx + vy * ny < MIN_WALL_ANGLE:
                continue
            if vx * ix + vy * iy < REVERSAL_DOT:
                continue
            return a
        return math.atan2(ny, nx)

    def _step_roomba(self, r, dt):
        hx, hy = r.heading
        dx = hx * self.speed * dt
        dy = hy * self.speed * dt * ASPECT
        hit_x = hit_y = False
        start = cell_of(r.x, r.y)

        # Axes move independently so a roomba can never slip diagonally through a corner.
        cur = cell_of(r.x, r.y)
        nx = r.x + dx
        target = cell_of(nx, r.y)
        if target != cur and not self._fits(target, r):
            hit_x = True
        else:
            r.x = nx

        cur = cell_of(r.x, r.y)
        ny = r.y + dy
        target = cell_of(r.x, ny)
        if target != cur and not self._fits(target, r):
            hit_y = True
        else:
            r.y = ny

        if hit_x or hit_y:
            nrm_x = -math.copysign(1, dx) if hit_x else 0.0
            nrm_y = -math.copysign(1, dy) if hit_y else 0.0
            length = math.hypot(nrm_x, nrm_y)
            r.angle = self._pick_heading((hx, hy), (nrm_x / length, nrm_y / length))

        after = cell_of(r.x, r.y)
        if after != start:
            old = set(self._cells_at(start))
            for cx, cy in self._cells_at(after):
                if (cx, cy) not in old:
                    self._touch(cx, cy)

    def _cells_at(self, anchor):
        ax, ay = anchor
        return [(cx, cy) for cy in range(ay, ay + self.roomba_h)
                for cx in range(ax, ax + self.roomba_w)]

    def _touch(self, cx, cy, pay=True):
        """A roomba has newly covered tile (cx, cy): clean `power` grime off it."""
        g = self.room.grime[cy][cx]
        if pay:
            self.touches += 1
        if g <= 0:
            return
        cleaned = min(g, self.power)
        self.room.grime[cy][cx] = g - cleaned
        if pay:
            self.touches_dirty += 1
            self.grime_cleaned += cleaned
            earned = cleaned * VALUE_PER_GRIME
            self.money += earned
            self.lifetime_earned += earned

    def touch_rate(self):
        """Average tiles newly touched per second by one roomba, over random headings."""
        return self.speed * (2 / math.pi) * (self.roomba_h + ASPECT * self.roomba_w)

    # --- simulation --------------------------------------------------------------------
    def update(self, dt):
        if dt <= 0:
            return
        before = self.lifetime_earned
        self.grime_regrown += self.room.accumulate(dt)
        remaining = dt
        while remaining > 1e-9:
            step = min(SIM_STEP, remaining)
            for r in self.roombas:
                self._step_roomba(r, step)
            remaining -= step
        self.play_time += dt
        self.level_time += dt
        self._track_level(dt)
        blend = 1 - math.exp(-dt / 10.0)
        self.income_per_sec += ((self.lifetime_earned - before) / dt - self.income_per_sec) * blend

    def simulate_offline(self, elapsed):
        """Statistically fast-forward `elapsed` real seconds at the offline rate.

        Returns (money_earned, effective_seconds).
        """
        elapsed = clamp(elapsed, 0, OFFLINE_CAP_SECONDS)
        remaining = elapsed * self.settings.offline_rate / 100.0
        effective = remaining
        room = self.room
        cells = room.open_cells
        total_earned = 0.0
        while remaining > 1e-9:
            step = min(OFFLINE_STEP, remaining)
            remaining -= step
            self.grime_regrown += room.accumulate(step)
            total = room.total_grime()
            if total <= 0:
                continue
            # Mean-field version of live play: roombas touch random tiles, each touch
            # removes up to `power`; touching a tile at most clears it, so the room's
            # grime can't fall faster than random touching clears tiles.
            touches = self.touch_rate() * len(self.roombas) * step
            mean = total / len(cells)
            removed = min(touches * min(self.power, mean),
                          total * (1 - math.exp(-touches / len(cells))))
            keep = 1 - removed / total
            for x, y in cells:
                room.grime[y][x] *= keep
            total_earned += removed * VALUE_PER_GRIME
            self.grime_cleaned += removed
        self.level_time += effective
        self._track_level(effective)
        self.money += total_earned
        self.lifetime_earned += total_earned
        return total_earned, effective

    # --- serialization -------------------------------------------------------------------
    def to_dict(self):
        return {
            "money": self.money,
            "lifetime_earned": self.lifetime_earned,
            "play_time": self.play_time,
            "levels": dict(self.levels),
            "room_level": self.room_level,
            "level_time": self.level_time,
            "room": self.room.to_dict(),
            "roombas": [{"x": r.x, "y": r.y, "angle": r.angle} for r in self.roombas],
            "grime": [[round(g, 3) for g in row] for row in self.room.grime],
            "settings": self.settings.to_dict(),
        }

    @classmethod
    def from_dict(cls, data, seed=None):
        """Rebuild a game from saved data. Raises ValueError/KeyError/TypeError if malformed."""
        # Saves written before rooms were generated have no "room" entry: default layout.
        room = Room.from_dict(data["room"]) if "room" in data else None
        game = cls(seed=seed, settings=Settings.from_dict(data.get("settings")), room=room)
        game.money = max(0.0, float(_finite(data["money"])))
        game.lifetime_earned = max(0.0, float(_finite(data["lifetime_earned"])))
        game.play_time = max(0.0, float(_finite(data.get("play_time", 0))))
        for key, cap in ((SPEED, SPEED_MAX_LEVEL), (POWER, POWER_MAX_LEVEL)):
            game.levels[key] = int(clamp(int(data["levels"][key]), 0, cap))

        game.room_level = int(clamp(_int(data.get("room_level", 1)), 1, MAX_ROOM_LEVEL))
        room = game.room
        room.grime_rate = grime_rate_for_level(game.room_level)
        game.level_time = max(0.0, float(_finite(data.get("level_time", 0))))
        grime = data["grime"]
        if len(grime) == room.height and all(len(row) == room.width for row in grime):
            for x, y in room.open_cells:
                room.grime[y][x] = clamp(float(_finite(grime[y][x])), 0.0, MAX_GRIME)

        game.roombas = []
        for entry in data["roombas"][:MAX_ROOMBAS]:
            x, y, angle = (float(_finite(entry[k])) for k in ("x", "y", "angle"))
            if game._fits(cell_of(x, y)):
                game.roombas.append(Roomba(x, y, angle))
            else:
                game.spawn_roomba()
        if not game.roombas:
            game.spawn_roomba()
        return game
