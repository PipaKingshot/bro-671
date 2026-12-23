#!/usr/bin/env python3
"""One-off: add name_history to data.json from the committed weekly snapshots.

Public IDs are stable from commit dabf6d5 (12 Nov 2026) onward, so only those
snapshots are used. Rows that already have name_history are left unchanged.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "data.json"
FIRST_STABLE = "dabf6d5"


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True)


def main() -> int:
    commits = git("log", "--reverse", "--format=%h %ad", "--date=short", f"{FIRST_STABLE}^..HEAD", "--", "data.json").split("\n")
    history: dict[int, list[dict]] = {}
    for line in filter(None, commits):
        commit, date = line.split()
        snapshot = json.loads(git("show", f"{commit}:data.json"))
        for row in snapshot.get("players") or []:
            name = ((row.get("profile") or {}).get("player") or {}).get("nick_name")
            if not name:
                continue
            entries = history.setdefault(int(row["public_id"]), [])
            if not entries or entries[-1]["name"] != name:
                entries.append({"name": name, "first_seen": date})
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    added = 0
    for row in data["players"]:
        if row.get("name_history"):
            continue
        current = ((row.get("profile") or {}).get("player") or {}).get("nick_name")
        entries = history.get(int(row["public_id"]), [])
        if not entries or entries[-1]["name"] != current:
            entries = entries + [{"name": current, "first_seen": None}]
        row["name_history"] = entries
        added += 1
    DATA_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Added name_history to {added} players")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
