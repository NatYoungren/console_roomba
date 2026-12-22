"""Headless game model: room, grime, roombas, economy, offline progress.

Nothing in here touches curses, so it can be tested and fast-forwarded freely.
"""

import math
import random
from dataclasses import dataclass

# Footprint of the standard roomba. Terminal cells are ~2x taller than wide, so 4x2 looks
# square on screen; other types set their own size in ROOMBA_TYPES.
ROOMBA_W = 2
ROOMBA_H = 2

# Room grid dimensions include the surrounding wall ring.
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

MAX_GRIME = 4.0
BASE_GRIME_RATE = 0.003     # room 1 regrowth, grime units per tile per second
RATE_GROWTH = 1.20          # regrowth multiplier for each further room
VALUE_PER_GRIME = 0.25      # money earned per unit of grime cleaned
START_GRIME = (3.6, 4.0)    # every room starts at/near max grime

# The next room starts automatically once the current room's grime has been below a threshold
# (a fraction of the grime bar) for ADVANCE_SECONDS. The threshold starts at THRESHOLD_START
# and rises by THRESHOLD_PER_MINUTE for every minute spent in the room, up to THRESHOLD_MAX,
# so a room can always be finished eventually.
MAX_ROOM_LEVEL = 50
THRESHOLD_START = 0.15
THRESHOLD_PER_MINUTE = 0.01
THRESHOLD_MAX = 0.25
ADVANCE_SECONDS = 3.0
# While grime is back above the threshold the timer drains at this fraction of its fill
# speed, so a brief bounce doesn't throw away all progress.
ADVANCE_DRAIN = 0.25
# Grime at or above GRIME_LEVEL_THRESHOLDS[i] displays as level i + 1 (0 = clean).
# Each visual level is exactly 1.0 grime wide (the top one is narrower), so removing
# >= 1.0 grime from a dirty tile always lowers it by at least one visual level.
GRIME_LEVEL_THRESHOLDS = (0.2, 1.2, 2.2, 3.2)
MIN_CLEAN_PER_TOUCH = 1.0

SIM_STEP = 0.05             # fixed physics step (seconds)
ASPECT = 0.5                # terminal cells are ~2x taller than wide
MIN_WALL_ANGLE = 0.3        # min sin(angle) between new heading and wall plane
REVERSAL_DOT = -0.95        # reject headings this close to straight back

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
SELL_REFUND = 0.5           # share of a roomba's total investment (price + upgrades) returned


# Juumba steering: every REDIRECT_BASE_INTERVAL * REDIRECT_DECAY ** (level - 1) seconds it turns
# towards the 8-way line of sight (up to REDIRECT_RANGE cells) holding the most grime.
REDIRECT_MAX_LEVEL = 5
REDIRECT_BASE_INTERVAL = 12.0
REDIRECT_DECAY = 0.75
REDIRECT_RANGE = 12

# Boomba burst: cleans every floor tile inside an ellipse that looks like a circle of this radius
# (in cell widths) on screen. It fires every PULSE_BASE_INTERVAL * PULSE_DECAY ** level seconds;
# the Collide upgrade also fires it on every bounce, and each Bump level scales the radius of
# bounces off other roombas (1.5x at level 1 up to 2.0x).
PULSE_BASE_INTERVAL = 8.0
PULSE_DECAY = 0.75
PULSE_MAX_LEVEL = 5
AOE_BASE_RADIUS = 3.0
AOE_RADIUS_STEP = 0.8
AOE_SIZE_MAX_LEVEL = 5
AOE_POWER_MAX_LEVEL = POWER_MAX_LEVEL
BUMP_BASE_MULT = 1.25
BUMP_STEP = 0.25
BUMP_MAX_LEVEL = 3

ROOMBA, SPEED, POWER = "roomba", "speed", "power"
REDIRECT, AOE_SIZE, AOE_POWER = "redirect", "aoe_size", "aoe_power"
PULSE, COLLIDE, BUMP = "pulse", "collide", "bump"
# Upgrade `key` is stored on a roomba as the `{key}_level` field.
UPGRADES = (SPEED, POWER, REDIRECT, AOE_SIZE, AOE_POWER, PULSE, COLLIDE, BUMP)
UPGRADE_COST = {SPEED: (25, 1.6), POWER: (30, 2.4), REDIRECT: (60, 2.0),
                AOE_SIZE: (40, 1.8), AOE_POWER: (30, 2.4), PULSE: (40, 1.8),
                COLLIDE: (80, 1.0), BUMP: (50, 2.0)}   # per-roomba (base, growth per level)
UPGRADE_MAX_LEVEL = {SPEED: SPEED_MAX_LEVEL, POWER: POWER_MAX_LEVEL, REDIRECT: REDIRECT_MAX_LEVEL,
                     AOE_SIZE: AOE_SIZE_MAX_LEVEL, AOE_POWER: AOE_POWER_MAX_LEVEL,
                     PULSE: PULSE_MAX_LEVEL, COLLIDE: 1, BUMP: BUMP_MAX_LEVEL}
# Upgrades that cannot be bought until another one has been.
UPGRADE_REQUIRES = {BUMP: COLLIDE}
ROOMBA_BASE_COST = 100
ROOMBA_COST_GROWTH = 2.4    # per roomba already owned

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


@dataclass(frozen=True)
class RoombaType:
    key: str
    name: str
    blurb: str
    unlock_room: int        # highest room level reached that unlocks buying this type
    price_mult: float
    speed_mult: float
    power_mult: float       # keep >= 1 so every touch still lowers a visual grime level
    width: int
    height: int
    upgrades: tuple         # which UPGRADES can be bought for this type
    octant_bias: float = 0.0    # chance a new heading is snapped to one of the 8 compass directions


STANDARD, BOOMBA, JUUMBA = "standard", "boomba", "juumba"
ROOMBA_TYPES = {t.key: t for t in (
    RoombaType(STANDARD, "Standard", "A reliable all-rounder.", 1, 1.0, 1.0, 1.0,
               ROOMBA_W, ROOMBA_H, (SPEED, POWER)),
    RoombaType(BOOMBA, "Boomba", "Tiny. Periodically bursts, cleaning the area around it.", 5, 1.5, 1.2, 1.0,
               1, 1, (SPEED, PULSE, AOE_SIZE, AOE_POWER, COLLIDE, BUMP)),
    RoombaType(JUUMBA, "Juumba", "Big and prefers 8-way travel. Can learn to steer towards dirt.", 10,
               2.0, 0.85, 1.0, 3, 3, (SPEED, POWER, REDIRECT), octant_bias=0.8),
)}


@dataclass
class Roomba:
    x: float
    y: float
    angle: float  # heading in "visual" space (radians, +y is down the screen)
    type: str = STANDARD
    speed_level: int = 0
    power_level: int = 0
    invested: float = 0.0   # money spent on it (price + upgrades); the basis of its sell value
    redirect_level: int = 0
    aoe_size_level: int = 0
    aoe_power_level: int = 0
    pulse_level: int = 0
    collide_level: int = 0
    bump_level: int = 0
    redirect_timer: float = 0.0     # seconds until the next redirect; not saved
    pulse_timer: float = PULSE_BASE_INTERVAL    # seconds until the next burst; not saved

    @property
    def heading(self):
        return math.cos(self.angle), math.sin(self.angle)

    @property
    def kind(self):
        return ROOMBA_TYPES[self.type]

    @property
    def width(self):
        return self.kind.width

    @property
    def height(self):
        return self.kind.height

    @property
    def upgrades(self):
        return self.kind.upgrades

    def speed_at(self, level):
        return (BASE_SPEED + SPEED_STEP * level) * self.kind.speed_mult

    def power_at(self, level):
        return min(MAX_GRIME, (BASE_POWER + POWER_STEP * level) * self.kind.power_mult)

    def redirect_interval_at(self, level):
        """Seconds between redirects, or None while the upgrade isn't bought."""
        return REDIRECT_BASE_INTERVAL * REDIRECT_DECAY ** (level - 1) if level > 0 else None

    def aoe_radius_at(self, level):
        return AOE_BASE_RADIUS + AOE_RADIUS_STEP * level

    def aoe_power_at(self, level):
        return min(MAX_GRIME, BASE_POWER + POWER_STEP * level)

    def pulse_interval_at(self, level):
        return PULSE_BASE_INTERVAL * PULSE_DECAY ** level

    def bump_mult_at(self, level):
        """Radius multiplier for bounces off other roombas."""
        return BUMP_BASE_MULT + BUMP_STEP * level if level else 1.0

    @property
    def speed(self):
        return self.speed_at(self.speed_level)

    @property
    def power(self):
        return self.power_at(self.power_level)

    @property
    def bursts(self):
        return PULSE in self.upgrades

    def level(self, key):
        return getattr(self, f"{key}_level")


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
        # Per-tile regrowth multiplier, so localized grime can be added later (see GAME_DESIGN.md).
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
        self.best_room = 1          # highest room level reached; unlocks roomba types
        if room is not None:
            self.room = room
        elif width is not None and height is not None:
            self.room = self._generate_room(width, height)
        else:
            self.room = Room() # TODO: Remove default room.
        self.roombas = []
        self.money = 0.0
        self.lifetime_earned = 0.0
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
        self.room_size_provider = None  # optional () -> (width, height) for automatically entered rooms
        self.advance_progress = 0.0     # seconds towards the next room, 0..ADVANCE_SECONDS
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
        for key in (ROOMBA, SPEED, POWER):
            costs[key] = self.cheapest_cost(key)
            if costs[key] is None:
                eta[key] = None
            else:
                gap = max(0.0, costs[key] - self.money)
                eta[key] = round(gap / income, 1) if income > 0 else None
        return {
            "play_time": self.play_time, "level_time": self.level_time,
            "room_level": self.room_level, "best_room": self.best_room, "money": self.money,
            "lifetime_earned": self.lifetime_earned, "debug_money": self.debug_money,
            "income_per_sec": income,
            "grime_total": room.total_grime(), "grime_fraction": self.grime_fraction(),
            "grime_mean_per_tile": room.total_grime() / cells,
            "grime_level_tiles": hist, "open_tiles": cells,
            "threshold": self.threshold, "can_advance": self.can_advance(),
            "advance_progress": self.advance_progress,
            "regrowth_rate": room.grime_rate,
            "regrowth_per_sec_total": room.grime_rate * cells,
            "roombas": len(self.roombas),
            "equipment": [{"type": r.type, "speed_level": r.speed_level,
                           "power_level": r.power_level, "speed": r.speed, "power": r.power,
                           **{f"{k}_level": r.level(k) for k in r.upgrades
                              if k not in (SPEED, POWER)}}
                          for r in self.roombas],
            "touch_rate_est": sum(self.touch_rate(r) for r in self.roombas),
            "capacity_est": sum(self.touch_rate(r) * r.power for r in self.roombas),
            "next_cost": costs, "afford_eta_s": eta,
            "counters": {"grime_cleaned": self.grime_cleaned,
                         "grime_regrown": self.grime_regrown,
                         "touches": self.touches, "touches_dirty": self.touches_dirty},
            "level": self.level_summary(),
        }

    def _generate_room(self, width, height):
        width = int(clamp(width, MIN_ROOM_W, MAX_ROOM_W))
        height = int(clamp(height, MIN_ROOM_H, MAX_ROOM_H))
        # Gaps fit the biggest roomba type the player can own, plus a cell of slack.
        clearance = 1 + max(max(k.width, k.height) for k in ROOMBA_TYPES.values()
                            if self.type_unlocked(k.key))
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
        """True while the grime is under the threshold and a further room exists."""
        return self.room_level < MAX_ROOM_LEVEL and self.grime_fraction() < self.threshold

    def new_room(self, width, height, cause="debug"):
        """Replace the room with a freshly generated, grimy one at the current room level.
        Money and upgrades are kept; existing roombas are re-placed in the new room."""
        if cause == "debug":
            self.debug_used = True
        self.best_room = max(self.best_room, self.room_level)
        self.room = self._generate_room(width, height)
        self.room.grime_rate = grime_rate_for_level(self.room_level)
        self._randomize_grime()
        self._reset_level_stats()
        self.advance_progress = 0.0
        old, self.roombas = self.roombas, []
        for r in old:
            if not self._place(r):
                break
        if not self.roombas:
            self.spawn_roomba()
        self._emit("room_new", cause=cause, room_level=self.room_level,
                   width=self.room.width, height=self.room.height,
                   open_tiles=len(self.room.open_cells), obstacles=len(self.room.obstacles),
                   regrowth_rate=self.room.grime_rate, grime_fraction=self.grime_fraction())

    def set_room_level(self, level, width=None, height=None, cause="debug"):
        """Jump to room `level` and start a fresh room there."""
        self.room_level = int(clamp(level, 1, MAX_ROOM_LEVEL))
        self.new_room(width or self.room.width, height or self.room.height, cause)

    def type_unlocked(self, type_key):
        return self.best_room >= ROOMBA_TYPES[type_key].unlock_room

    def roombas_full(self):
        return len(self.roombas) >= MAX_ROOMBAS

    def roomba_cost(self, type_key=STANDARD):
        return round(ROOMBA_BASE_COST * ROOMBA_COST_GROWTH ** (len(self.roombas) - 1)
                     * ROOMBA_TYPES[type_key].price_mult)

    def upgrade_cost(self, r, key):
        base, growth = UPGRADE_COST[key]
        return round(base * growth ** r.level(key))

    def upgrade_locked(self, r, key):
        """True while the upgrade `key` requires hasn't been bought."""
        need = UPGRADE_REQUIRES.get(key)
        return need is not None and r.level(need) == 0

    def upgrade_maxed(self, r, key):
        """True when there is nothing left to buy: maxed out, or not an upgrade for this type."""
        return key not in r.upgrades or r.level(key) >= UPGRADE_MAX_LEVEL[key]

    def sell_value(self, r):
        return round(SELL_REFUND * r.invested)

    def cheapest_cost(self, key):
        """Price of the cheapest purchase of `key` (a standard roomba, or an upgrade on any
        roomba), or None if there is none left."""
        if key == ROOMBA:
            return None if self.roombas_full() else self.roomba_cost()
        costs = [self.upgrade_cost(r, key) for r in self.roombas if not self.upgrade_maxed(r, key)]
        return min(costs) if costs else None

    def _index_of(self, roomba):
        return next(i for i, r in enumerate(self.roombas) if r is roomba)

    def _log_purchase(self, item, level, cost, **extra):
        self.level_stats["purchases"].append(
            {"item": item, "level": level, "cost": cost, "at": self.level_time})
        self._emit("purchase", item=item, level=level, cost=cost, **extra)

    def buy_roomba(self, type_key=STANDARD):
        """Buy a new roomba of `type_key`. Returns (success, message)."""
        kind = ROOMBA_TYPES[type_key]
        if not self.type_unlocked(type_key):
            return False, f"{kind.name} unlocks at room {kind.unlock_room}."
        if self.roombas_full():
            return False, "Already at max."
        cost = self.roomba_cost(type_key)
        if self.money < cost:
            return False, f"Need {fmt_money(cost)}."
        if not self.spawn_roomba(type_key, invested=cost):
            return False, "No room to place a roomba."
        self.money -= cost
        self._log_purchase(ROOMBA, len(self.roombas), cost, roomba_type=type_key)
        return True, f"Bought a {kind.name} roomba!"

    def buy_upgrade(self, roomba, key):
        """Upgrade one roomba. Returns (success, message)."""
        if self.upgrade_maxed(roomba, key):
            return False, "Already at max."
        if self.upgrade_locked(roomba, key):
            return False, f"Buy {UPGRADE_REQUIRES[key]} first."
        cost = self.upgrade_cost(roomba, key)
        if self.money < cost:
            return False, f"Need {fmt_money(cost)}."
        setattr(roomba, f"{key}_level", roomba.level(key) + 1)
        roomba.invested += cost
        self.money -= cost
        self._log_purchase(key, roomba.level(key), cost, roomba=self._index_of(roomba))
        return True, "Upgraded!"

    def sell_roomba(self, roomba):
        """Sell a roomba for SELL_REFUND of what was spent on it. Returns (success, message)."""
        if len(self.roombas) <= 1:
            return False, "You can't sell your only roomba."
        refund = self.sell_value(roomba)
        index = self._index_of(roomba)
        del self.roombas[index]
        self.money += refund
        self._emit("sell", roomba=index, roomba_type=roomba.type, refund=refund,
                   roombas=len(self.roombas))
        return True, f"Sold for {fmt_money(refund)}."

    def footprint(self, r):
        """Grid cells covered by roomba `r` (its x/y is the footprint's top-left corner)."""
        return self._cells_at(cell_of(r.x, r.y), r)

    def _on_floor(self, anchor, r):
        ax, ay = anchor
        return not any(self.room.is_solid(cx, cy) for cy in range(ay, ay + r.height)
                       for cx in range(ax, ax + r.width))

    def _fits(self, anchor, r):
        """True if roomba `r` with its top-left at `anchor` is on open floor and overlaps no other."""
        if not self._on_floor(anchor, r):
            return False
        ax, ay = anchor
        for o in self.roombas:
            if o is r:
                continue
            ox, oy = cell_of(o.x, o.y)
            if ax < ox + o.width and ox < ax + r.width and ay < oy + o.height and oy < ay + r.height:
                return False
        return True

    def _place(self, r):
        """Put roomba `r` on a random free spot with a random heading. False if nothing fits."""
        free = [c for c in self.room.open_cells if self._fits(c, r)]
        if not free:
            return False
        x, y = self.rng.choice(free)
        r.x, r.y, r.angle = float(x), float(y), self.rng.uniform(0, 2 * math.pi)
        self.roombas.append(r)
        for cx, cy in self._cells_at((x, y), r):
            self._touch(cx, cy, r.power, pay=False)  # placing a roomba cleans under it, but earns nothing
        return True

    def spawn_roomba(self, type_key=STANDARD, invested=0.0, **levels):
        """Add a roomba (`levels`: `{key}_level` upgrade levels) on a random free spot.
        Returns it, or None if nothing fits."""
        r = Roomba(0.0, 0.0, 0.0, type_key, invested=invested, **levels)
        return r if self._place(r) else None

    def _pick_heading(self, incoming, normal, octant_bias=0.0):
        """Random heading that leaves the surface and isn't a straight reversal. With
        probability `octant_bias` a candidate is snapped to the nearest of 8 compass directions."""
        nx, ny = normal
        ix, iy = incoming
        for _ in range(64):
            a = self.rng.uniform(0, 2 * math.pi)
            if octant_bias and self.rng.random() < octant_bias:
                a = round(a / (math.pi / 4)) * (math.pi / 4)
            vx, vy = math.cos(a), math.sin(a)
            if vx * nx + vy * ny < MIN_WALL_ANGLE:
                continue
            if vx * ix + vy * iy < REVERSAL_DOT:
                continue
            return a
        return math.atan2(ny, nx)

    def _redirect(self, r):
        """Turn `r` towards the 8-way line of sight with the most grime; keep going if none has any."""
        ax, ay = cell_of(r.x, r.y)
        cx, cy = ax + (r.width - 1) / 2, ay + (r.height - 1) / 2
        first = max(r.width, r.height) // 2 + 1         # start just outside the footprint
        best, best_total = None, 0.0
        for i in range(8):
            a = i * math.pi / 4
            sx, sy = math.cos(a), math.sin(a) * ASPECT
            scale = 1 / max(abs(sx), abs(sy))           # one cell per step along the longer axis
            seen, total = set(), 0.0
            for step in range(first, first + REDIRECT_RANGE):
                cell = cell_of(cx + sx * scale * step, cy + sy * scale * step)
                if self.room.is_solid(*cell):
                    break
                if cell not in seen:
                    seen.add(cell)
                    total += self.room.grime[cell[1]][cell[0]]
            if total > best_total:
                best, best_total = a, total
        if best is not None:
            r.angle = best

    def _burst(self, r, bumped=False):
        """Boomba burst: clean every floor tile in an on-screen circle around `r`."""
        radius = r.aoe_radius_at(r.aoe_size_level)
        if bumped:
            radius *= r.bump_mult_at(r.bump_level)
        power = r.aoe_power_at(r.aoe_power_level)
        ax, ay = cell_of(r.x, r.y)
        cx, cy = ax + (r.width - 1) / 2, ay + (r.height - 1) / 2
        ry = radius * ASPECT
        for y in range(int(cy - ry), int(cy + ry) + 1):
            for x in range(int(cx - radius), int(cx + radius) + 1):
                if ((x - cx) / radius) ** 2 + ((y - cy) / ry) ** 2 <= 1 and not self.room.is_solid(x, y):
                    self._clean(x, y, power)

    def _step_roomba(self, r, dt):
        if r.redirect_level:
            r.redirect_timer -= dt
            if r.redirect_timer <= 0:
                self._redirect(r)
                r.redirect_timer += r.redirect_interval_at(r.redirect_level)
        if r.bursts:
            r.pulse_timer -= dt
            if r.pulse_timer <= 0:
                self._burst(r)
                r.pulse_timer += r.pulse_interval_at(r.pulse_level)
        hx, hy = r.heading
        dx = hx * r.speed * dt
        dy = hy * r.speed * dt * ASPECT
        hit_x = hit_y = bumped = False
        start = cell_of(r.x, r.y)

        # Axes move independently so a roomba can never slip diagonally through a corner.
        cur = cell_of(r.x, r.y)
        nx = r.x + dx
        target = cell_of(nx, r.y)
        if target != cur and not self._fits(target, r):
            hit_x = True
            bumped = self._on_floor(target, r)          # floor, so another roomba is in the way
        else:
            r.x = nx

        cur = cell_of(r.x, r.y)
        ny = r.y + dy
        target = cell_of(r.x, ny)
        if target != cur and not self._fits(target, r):
            hit_y = True
            bumped = bumped or self._on_floor(target, r)
        else:
            r.y = ny

        if hit_x or hit_y:
            nrm_x = -math.copysign(1, dx) if hit_x else 0.0
            nrm_y = -math.copysign(1, dy) if hit_y else 0.0
            length = math.hypot(nrm_x, nrm_y)
            r.angle = self._pick_heading((hx, hy), (nrm_x / length, nrm_y / length),
                                         r.kind.octant_bias)
            if r.collide_level:
                self._burst(r, bumped)
                r.pulse_timer = r.pulse_interval_at(r.pulse_level)  # a burst just happened

        after = cell_of(r.x, r.y)
        if after != start:
            old = set(self._cells_at(start, r))
            for cx, cy in self._cells_at(after, r):
                if (cx, cy) not in old:
                    self._touch(cx, cy, r.power)

    def _cells_at(self, anchor, r):
        ax, ay = anchor
        return [(cx, cy) for cy in range(ay, ay + r.height)
                for cx in range(ax, ax + r.width)]

    def _clean(self, cx, cy, power, pay=True):
        """Remove up to `power` grime from tile (cx, cy); the grime removed is paid out unless
        `pay` is False. Returns the amount removed."""
        cleaned = min(self.room.grime[cy][cx], power)
        self.room.grime[cy][cx] -= cleaned
        if pay and cleaned > 0:
            self.grime_cleaned += cleaned
            earned = cleaned * VALUE_PER_GRIME
            self.money += earned
            self.lifetime_earned += earned
        return cleaned

    def _touch(self, cx, cy, power, pay=True):
        """A roomba has newly covered tile (cx, cy): clean `power` grime off it."""
        if pay:
            self.touches += 1
        if self._clean(cx, cy, power, pay) > 0 and pay:
            self.touches_dirty += 1

    def touch_rate(self, r):
        """Average tiles newly touched per second by roomba `r`, over random headings."""
        return r.speed * (2 / math.pi) * (r.height + ASPECT * r.width)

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
        self._update_advance(dt)

    def _update_advance(self, dt):
        """Fill the room timer while grime is under the threshold, drain it slowly otherwise;
        entering the next room when it is full."""
        if self.can_advance():
            self.advance_progress = min(ADVANCE_SECONDS, self.advance_progress + dt)
        else:
            self.advance_progress = max(0.0, self.advance_progress - dt * ADVANCE_DRAIN)
        if self.advance_progress >= ADVANCE_SECONDS:
            self._emit("room_advance", summary=self.level_summary())
            size = self.room_size_provider() if self.room_size_provider else (None, None)
            self.set_room_level(self.room_level + 1, *size, cause="advance")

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
            # Statistical stand-in for live play: never clears faster than random touching could.
            touch_rates = [self.touch_rate(r) * step for r in self.roombas]
            touches = sum(touch_rates)
            mean = total / len(cells)
            removed = min(sum(t * min(r.power, mean) for t, r in zip(touch_rates, self.roombas)),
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

    def to_dict(self):
        return {
            "money": self.money,
            "lifetime_earned": self.lifetime_earned,
            "play_time": self.play_time,
            "room_level": self.room_level,
            "best_room": self.best_room,
            "level_time": self.level_time,
            "room": self.room.to_dict(),
            "roombas": [{"x": r.x, "y": r.y, "angle": r.angle, "type": r.type,
                         "invested": r.invested,
                         **{f"{key}_level": r.level(key) for key in UPGRADES}}
                        for r in self.roombas],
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

        game.room_level = int(clamp(_int(data.get("room_level", 1)), 1, MAX_ROOM_LEVEL))
        game.best_room = int(clamp(_int(data.get("best_room", game.room_level)),
                                   game.room_level, MAX_ROOM_LEVEL))
        room = game.room
        room.grime_rate = grime_rate_for_level(game.room_level)
        game.level_time = max(0.0, float(_finite(data.get("level_time", 0))))
        grime = data["grime"]
        if len(grime) == room.height and all(len(row) == room.width for row in grime):
            for x, y in room.open_cells:
                room.grime[y][x] = clamp(float(_finite(grime[y][x])), 0.0, MAX_GRIME)

        # Saves from before per-roomba upgrades kept one speed/power level for everyone.
        legacy = data.get("levels", {})
        game.roombas = []
        for entry in data["roombas"][:MAX_ROOMBAS]:
            x, y, angle = (float(_finite(entry[k])) for k in ("x", "y", "angle"))
            type_key = entry.get("type", STANDARD)
            if type_key not in ROOMBA_TYPES:
                type_key = STANDARD
            levels = {f"{key}_level": int(clamp(int(entry.get(f"{key}_level", legacy.get(key, 0))),
                                                0, UPGRADE_MAX_LEVEL[key]))
                      if key in ROOMBA_TYPES[type_key].upgrades else 0 for key in UPGRADES}
            invested = max(0.0, float(_finite(entry.get("invested", 0.0))))
            r = Roomba(x, y, angle, type_key, invested=invested, **levels)
            if game._fits(cell_of(x, y), r):
                game.roombas.append(r)
            else:
                game.spawn_roomba(type_key, invested, **levels)
        if not game.roombas:
            game.spawn_roomba()
        return game
