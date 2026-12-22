"""The Buy / Upgrade / Manage menus: what each one lists, independent of curses."""

from dataclasses import dataclass
from typing import Callable

from . import game as G
from .game import fmt_money

MENUS = ("buy", "upgrade", "manage")
MENU_LABELS = {"buy": "Buy", "upgrade": "Upgrade", "manage": "Manage"}
ROOMBA_MENUS = ("upgrade", "manage")    # menus that act on one selected roomba

UPGRADE_NAMES = {G.SPEED: "Speed", G.POWER: "Power", G.REDIRECT: "Redirect",
                 G.AOE_SIZE: "AoE Size", G.AOE_POWER: "AoE Strength", G.PULSE: "Pulse Rate",
                 G.COLLIDE: "Collide Burst", G.BUMP: "Bump AoE"}


@dataclass
class Row:
    name: str
    price: str
    state: str                  # afford | poor | normal | locked | maxed
    desc: str
    run: Callable               # performs the action, returns (success, message)


def _money_state(game, cost):
    return "afford" if game.money >= cost else "poor"


def buy_rows(game):
    rows = []
    for key, kind in G.ROOMBA_TYPES.items():
        stats = (f"{kind.width}x{kind.height}  Speed x{kind.speed_mult:g}  "
                 f"Power x{kind.power_mult:g}")
        run = lambda key=key: game.buy_roomba(key)
        if not game.type_unlocked(key):
            rows.append(Row(kind.name, f"room {kind.unlock_room}", "locked",
                            f"Locked: reach room {kind.unlock_room}. {kind.blurb}", run))
        elif game.roombas_full():
            rows.append(Row(kind.name, "FULL", "maxed",
                            f"You own the most roombas you can ({G.MAX_ROOMBAS}).", run))
        else:
            cost = game.roomba_cost(key)
            rows.append(Row(kind.name, fmt_money(cost), _money_state(game, cost),
                            f"{kind.blurb} {stats}", run))
    return rows


def _upgrade_desc(roomba, key, level):
    """What buying level `level + 1` of `key` changes."""
    if key == G.SPEED:
        return f"Speed {roomba.speed:.1f} -> {roomba.speed_at(level + 1):.1f} tiles/s"
    if key == G.POWER:
        return (f"Grime cleaned per tile touched: {roomba.power:.1f} -> "
                f"{roomba.power_at(level + 1):.1f}")
    if key == G.REDIRECT:
        new = roomba.redirect_interval_at(level + 1)
        if level == 0:
            return f"Turns towards the dirtiest line of sight every {new:.1f}s."
        return f"Turns towards dirt every {roomba.redirect_interval_at(level):.1f}s -> {new:.1f}s"
    if key == G.AOE_SIZE:
        return f"AoE radius {roomba.aoe_radius_at(level):.1f} -> {roomba.aoe_radius_at(level + 1):.1f}"
    if key == G.AOE_POWER:
        return (f"Grime cleaned per AoE tile: {roomba.aoe_power_at(level):.1f} -> "
                f"{roomba.aoe_power_at(level + 1):.1f}")
    if key == G.PULSE:
        return (f"Bursts every {roomba.pulse_interval_at(level):.1f}s -> "
                f"{roomba.pulse_interval_at(level + 1):.1f}s")
    if key == G.COLLIDE:
        return "Also bursts whenever it bounces off a wall, furniture or roomba."
    return (f"AoE radius x{roomba.bump_mult_at(level):.2f} -> x{roomba.bump_mult_at(level + 1):.2f} "
            "when bouncing off roombas")


def upgrade_rows(game, roomba):
    rows = []
    for key in roomba.upgrades:
        level = roomba.level(key)
        name = f"{UPGRADE_NAMES[key]}  Lv {level}/{G.UPGRADE_MAX_LEVEL[key]}"
        run = lambda key=key: game.buy_upgrade(roomba, key)
        if game.upgrade_maxed(roomba, key):
            rows.append(Row(name, "MAX", "maxed", "Fully upgraded.", run))
            continue
        if game.upgrade_locked(roomba, key):
            need = UPGRADE_NAMES[G.UPGRADE_REQUIRES[key]]
            rows.append(Row(name, "locked", "locked", f"Locked: buy {need} first.", run))
            continue
        cost = game.upgrade_cost(roomba, key)
        rows.append(Row(name, fmt_money(cost), _money_state(game, cost),
                        _upgrade_desc(roomba, key, level), run))
    return rows


def manage_rows(game, roomba):
    can_sell = len(game.roombas) > 1
    desc = (f"Refunds {G.SELL_REFUND:.0%} of the {fmt_money(roomba.invested)} spent on it."
            if can_sell else "You can't sell your only roomba.")
    return [Row("Sell", f"+{fmt_money(game.sell_value(roomba))}", "normal" if can_sell else "locked",
                desc, lambda: game.sell_roomba(roomba))]


def rows(game, menu, roomba=None):
    if menu == "buy":
        return buy_rows(game)
    return (upgrade_rows if menu == "upgrade" else manage_rows)(game, roomba)


def affordable(game, menu):
    """Whether the menu currently offers something the player can pay for."""
    if menu == "buy":
        return any(r.state == "afford" for r in buy_rows(game))
    if menu == "upgrade":
        return any(r.state == "afford" for roomba in game.roombas
                   for r in upgrade_rows(game, roomba))
    return False
