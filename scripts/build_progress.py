#!/usr/bin/env python3
"""Build a browser-friendly progress history from committed public snapshots."""

from __future__ import annotations

import json
import subprocess
from collections import OrderedDict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "data.json"
OUTPUT_PATH = ROOT / "progress.json"

METRICS = [
    {"key": "power", "label": "Power", "category": "Player", "format": "number"},
    {"key": "kills", "label": "Kills", "category": "Player", "format": "number"},
    {"key": "town_center", "label": "Town Center", "category": "Player", "format": "town_center"},
    {"key": "mystic", "label": "Mystic Trial", "category": "Scores", "format": "number"},
    {"key": "migrant", "label": "Migration score", "category": "Scores", "format": "number"},
    {"key": "coliseum", "label": "Coliseum", "category": "Trials", "format": "number"},
    {"key": "forest", "label": "Forest of Life", "category": "Trials", "format": "number"},
    {"key": "crystal", "label": "Crystal Cave", "category": "Trials", "format": "number"},
    {"key": "knowledge", "label": "Knowledge Nexus", "category": "Trials", "format": "number"},
    {"key": "molten", "label": "Molten Fort", "category": "Trials", "format": "number"},
    {"key": "radiant", "label": "Radiant Spire", "category": "Trials", "format": "number"},
    {"key": "power_rank", "label": "Kingdom power rank", "category": "Ranks", "format": "rank", "lower_better": True},
    {"key": "kills_rank", "label": "Kingdom kills rank", "category": "Ranks", "format": "rank", "lower_better": True},
    {"key": "town_center_rank", "label": "Kingdom city rank", "category": "Ranks", "format": "rank", "lower_better": True},
    {"key": "mystic_rank", "label": "Kingdom Mystic rank", "category": "Ranks", "format": "rank", "lower_better": True},
    {"key": "migrant_rank", "label": "Kingdom migration rank", "category": "Ranks", "format": "rank", "lower_better": True},
    {"key": "coliseum_rank", "label": "Kingdom Coliseum rank", "category": "Ranks", "format": "rank", "lower_better": True},
    {"key": "forest_rank", "label": "Kingdom Forest rank", "category": "Ranks", "format": "rank", "lower_better": True},
    {"key": "crystal_rank", "label": "Kingdom Crystal rank", "category": "Ranks", "format": "rank", "lower_better": True},
    {"key": "knowledge_rank", "label": "Kingdom Knowledge rank", "category": "Ranks", "format": "rank", "lower_better": True},
    {"key": "molten_rank", "label": "Kingdom Molten rank", "category": "Ranks", "format": "rank", "lower_better": True},
    {"key": "radiant_rank", "label": "Kingdom Radiant rank", "category": "Ranks", "format": "rank", "lower_better": True},
]

BOARD_KEYS = {
    "Coliseum": "coliseum",
    "Forest of Life": "forest",
    "Crystal Cave": "crystal",
    "Knowledge Nexus": "knowledge",
    "Molten Fort": "molten",
    "Radiant Spire": "radiant",
}


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True)


def snapshot_values(row: dict) -> list[int | float | None]:
    profile = row.get("profile") or {}
    player = profile.get("player") or {}
    ranks = profile.get("ranks") or {}
    boards = {board.get("name"): board for board in ranks.get("leaderboards") or []}
    values = {
        "power": player.get("power"),
        "kills": player.get("kills"),
        "town_center": player.get("town_center_level"),
        "mystic": ranks.get("mystic_trial"),
        "migrant": ranks.get("migrant_score"),
        "power_rank": ranks.get("power_rank"),
        "kills_rank": ranks.get("kills_rank"),
        "town_center_rank": ranks.get("town_center_rank"),
        "mystic_rank": ranks.get("mystic_rank"),
        "migrant_rank": ranks.get("migrant_rank"),
    }
    for board_name, key in BOARD_KEYS.items():
        board = boards.get(board_name) or {}
        values[key] = board.get("value")
        values[f"{key}_rank"] = board.get("kingdom_rank")
    return [values.get(metric["key"]) for metric in METRICS]


def compact_snapshot(data: dict, commit: str) -> dict:
    players = {}
    for row in data.get("players") or []:
        public_id = row.get("public_id")
        profile = row.get("profile") or {}
        player = profile.get("player") or {}
        if public_id is None or not player.get("nick_name"):
            continue
        players[str(public_id)] = {
            "name": player["nick_name"],
            "membership": row.get("membership") or "current",
            "origin": row.get("origin") or "BRO",
            "values": snapshot_values(row),
            "avatar": player.get("avatar_url"),
        }
    return {
        "at": data.get("retrieved_at"),
        "commit": commit[:7],
        "players": players,
    }


def main() -> int:
    snapshots_by_time: OrderedDict[str, dict] = OrderedDict()
    # Keep every snapshot already published: the repo's git history does not reach back
    # before it was created, so progress.json itself is the long-term record.
    if OUTPUT_PATH.exists():
        try:
            for snapshot in json.loads(OUTPUT_PATH.read_text(encoding="utf-8")).get("snapshots") or []:
                if snapshot.get("at"):
                    snapshots_by_time[snapshot["at"]] = snapshot
        except json.JSONDecodeError:
            pass
    revisions = git("log", "--format=%H", "--reverse", "--", "data.json").splitlines()
    for revision in revisions:
        try:
            data = json.loads(git("show", f"{revision}:data.json"))
        except (json.JSONDecodeError, subprocess.CalledProcessError):
            continue
        retrieved_at = data.get("retrieved_at")
        if retrieved_at:
            snapshots_by_time[retrieved_at] = compact_snapshot(data, revision)

    current = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    current_at = current.get("retrieved_at")
    if current_at:
        snapshots_by_time[current_at] = compact_snapshot(current, "working")

    output = {
        "generated_at": current_at,
        "metrics": METRICS,
        "snapshots": sorted(snapshots_by_time.values(), key=lambda s: s["at"]),
    }
    OUTPUT_PATH.write_text(
        json.dumps(output, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    print(f"Built {len(output['snapshots'])} progress snapshots in {OUTPUT_PATH.name}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
