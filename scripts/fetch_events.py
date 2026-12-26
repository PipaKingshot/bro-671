#!/usr/bin/env python3
"""Store MightPulse event-score results for players on the BRO roster.

Events covered by the API: Officer Project, Armament Competition, All Out and Strongest
Governor (top 100 per board, captured near the end of each event). Rows are matched to the
roster by identity key (HMAC of the game ID) or, failing that, a unique exact current name.
Roster players are kept as Ref # (public_id); everyone else in the top 100 is kept under their
identity key ("k"), so a player who joins BRO later brings their earlier placements with them
(each run links stored "k" rows to the roster). Each row: id or k, rank, score, and the
alliance tag at the time ("a"). No game IDs or outsider names are written. The result,
events.json, is published only inside roster.enc.json. Stored events are never removed.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from refresh_roster import identity_key  # noqa: E402


ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "data.json"
EVENTS_PATH = ROOT / "events.json"
API = "https://api.mightpulse.com/v1"
KINGDOM = 671
MAX_EVENT_FETCHES = 40  # per run; older events are filled in on later runs
ROW_FORMAT = 2  # 2 = outsiders kept under identity key; final events stored in an older format are fetched once more


def api_get(api_key: str, path: str, params: dict | None = None) -> dict | list:
    url = f"{API}{path}" + (f"?{urllib.parse.urlencode(params)}" if params else "")
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "User-Agent": "BRO-671-roster-refresh/1.0",
        },
    )
    for attempt in range(6):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                if response.status == 200:
                    return json.load(response)
                header = response.headers.get("Retry-After") or ""
        except urllib.error.HTTPError as error:
            if error.code not in (429, 502, 503) or attempt == 5:
                detail = error.read(200).decode("utf-8", "replace")
                raise RuntimeError(f"HTTP {error.code} for {path.split('/')[1]} event data: {detail}") from None
            header = error.headers.get("Retry-After") or ""
        wait = min(int(header) + 2 if header.isdigit() else 30, 75)
        print(f"Event data: waiting {wait}s before retrying (attempt {attempt + 1}).")
        time.sleep(wait)
    raise RuntimeError("Event data still not ready after 6 attempts")


def find_events(listing) -> list[dict]:
    """The event list, whatever wrapper it comes in: dicts that carry a date_key."""
    found: list[dict] = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("date_key") and (node.get("slug") or node.get("event_id") or node.get("event")):
                found.append(node)
                return
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(listing)
    return found


def event_slug(event: dict) -> str:
    return str(event.get("slug") or event.get("event") or str(event.get("event_id", "")).split(":")[0])


def main() -> int:
    api_key = os.environ.get("MIGHTPULSE_API_KEY", "").strip()
    secret = os.environ.get("ROSTER_IDENTITY_KEY", "").strip()
    if not api_key or not secret:
        raise RuntimeError("MIGHTPULSE_API_KEY and ROSTER_IDENTITY_KEY are required")

    roster = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    by_key = {row["identity_key"]: int(row["public_id"]) for row in roster["players"] if row.get("identity_key")}
    by_name: dict[str, list[int]] = {}
    for row in roster["players"]:
        name = ((row.get("profile") or {}).get("player") or {}).get("nick_name")
        if name:
            by_name.setdefault(name, []).append(int(row["public_id"]))

    store = json.loads(EVENTS_PATH.read_text(encoding="utf-8")) if EVENTS_PATH.exists() else {}
    events: dict[str, dict] = store.get("events") or {}

    linked = 0
    for stored in events.values():
        for board in stored.get("boards") or []:
            for row in board.get("rows") or []:
                if "k" in row and row["k"] in by_key:
                    row["id"] = by_key[row.pop("k")]
                    linked += 1

    listing = api_get(api_key, f"/kingdoms/{KINGDOM}/event-scores")
    available = find_events(listing)
    fetched = matched_rows = outsider_rows = unmatched_bro = 0
    for event in available:
        slug, date_key = event_slug(event), str(event["date_key"])
        event_id = f"{slug}:{date_key}"
        previous = events.get(event_id) or {}
        if previous.get("final") and previous.get("format", 1) >= ROW_FORMAT:
            continue
        if fetched >= MAX_EVENT_FETCHES:
            break
        detail = api_get(api_key, f"/kingdoms/{KINGDOM}/event-scores/{slug}/{date_key}", {"board": "all"})
        fetched += 1
        snapshot = detail.get("snapshot") or {}
        boards = []
        for board in detail.get("boards") or []:
            rows = []
            for row in board.get("rows") or []:
                governor_id = row.get("governor_id")
                if not governor_id:
                    continue  # kingdom-level rows
                key = identity_key(secret, str(governor_id))
                public_id = by_key.get(key)
                current = row.get("current") or {}
                alliance = current.get("alliance_abbr") or None
                if public_id is None:
                    ids = by_name.get(current.get("nick_name") or "", [])
                    public_id = ids[0] if len(ids) == 1 else None
                if public_id is None:
                    if alliance == "BRO":
                        unmatched_bro += 1
                    outsider_rows += 1
                    rows.append({"k": key, "rank": row.get("rank"), "score": row.get("score"), "a": alliance})
                    continue
                matched_rows += 1
                rows.append({"id": public_id, "rank": row.get("rank"), "score": row.get("score"), "a": alliance})
            boards.append(
                {
                    "key": board.get("key"),
                    "name": board.get("name"),
                    "type": board.get("type"),
                    "scope": board.get("scope"),
                    "stage": board.get("stage"),
                    "top_n": board.get("top_n"),
                    "count": board.get("count"),
                    "rows": rows,
                }
            )
        old_count = sum(len(b.get("rows") or []) for b in previous.get("boards") or [])
        if previous.get("final") and sum(len(b["rows"]) for b in boards) < old_count:
            print(f"Kept the stored {event_id}: the new copy had fewer rows.")
            previous["format"] = ROW_FORMAT
            continue
        events[event_id] = {
            "slug": slug,
            "name": detail.get("name") or event.get("name"),
            "title": detail.get("title") or event.get("title"),
            "date_key": date_key,
            "begin_ts": detail.get("begin_ts") or event.get("begin_ts"),
            "end_ts": detail.get("end_ts") or event.get("end_ts"),
            "status": detail.get("status") or event.get("status"),
            "final": bool(snapshot.get("is_final_result")) or (detail.get("status") == "ended"),
            "captured_at": snapshot.get("captured_at"),
            "format": ROW_FORMAT,
            "boards": boards,
        }

    output = {
        "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "kingdom": KINGDOM,
        "events": dict(sorted(events.items(), key=lambda item: str(item[1].get("begin_ts") or item[0]))),
    }
    tmp = EVENTS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(output, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    tmp.replace(EVENTS_PATH)
    print(
        f"Event scores: {len(available)} events listed, {fetched} fetched, {len(events)} stored; "
        f"{matched_rows} roster placements, {outsider_rows} other placements kept by key, "
        f"{linked} earlier placements linked to the roster; {unmatched_bro} BRO-tagged rows not matched to the roster."
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:  # noqa: BLE001
        print(f"Event scores failed: {error}", file=sys.stderr)
        sys.exit(1)
