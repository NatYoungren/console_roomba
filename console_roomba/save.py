"""JSON save/load with atomic writes."""

import json
import os
import time

from .game import Game

SAVE_VERSION = 1


def default_save_path():
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "console_roomba", "save.json")


def save_game(game, path):
    payload = {"version": SAVE_VERSION, "saved_at": time.time(), "game": game.to_dict()}
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f)
    os.replace(tmp, path)


def load_game(path, now=None):
    """Return (game, elapsed_seconds, note).

    `game` is None when no usable save exists. A corrupt save is moved aside to
    `<path>.corrupt` and reported via `note`.
    """
    if not os.path.exists(path):
        return None, 0.0, None
    try:
        with open(path, encoding="utf-8") as f:
            payload = json.load(f)
        if payload.get("version") != SAVE_VERSION:
            raise ValueError("unsupported save version")
        game = Game.from_dict(payload["game"])
        saved_at = payload["saved_at"]
        if isinstance(saved_at, bool) or not isinstance(saved_at, (int, float)):
            raise ValueError("bad timestamp")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        backup = f"{path}.corrupt"
        try:
            os.replace(path, backup)
        except OSError:
            backup = None
        note = f"Save unreadable ({exc}); started fresh."
        if backup:
            note += f" Old file kept at {backup}"
        return None, 0.0, note
    elapsed = max(0.0, (time.time() if now is None else now) - saved_at)
    return game, elapsed, None
