#!/usr/bin/env python3
"""Refresh the public BRO roster from MightPulse without publishing game IDs."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "data.json"
API_URL = "https://api.mightpulse.com/v1/alliances/671/BRO"
PLAYER_URL = "https://api.mightpulse.com/v1/players"
MINIMUM_ROSTER_SIZE = 20


def api_get(api_key: str) -> dict:
    query = urllib.parse.urlencode(
        {
            "include": "info,members_full",
            "wait": "30",
            "max_age": "3600",
        }
    )
    request = urllib.request.Request(
        f"{API_URL}?{query}",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "User-Agent": "BRO-671-roster-refresh/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        detail = error.read(500).decode("utf-8", "replace")
        raise RuntimeError(f"MightPulse returned HTTP {error.code}: {detail}") from error


def pick(source: dict | None, fields: tuple[str, ...]) -> dict:
    source = source or {}
    return {field: source.get(field) for field in fields if field in source}


def sanitize_profile(raw: dict) -> dict:
    player = raw.get("player") or {}
    alliance = player.get("alliance") or {}
    ranks = raw.get("ranks") or {}
    heroes = raw.get("heroes") or []
    gear = raw.get("gov_gear") or {}

    public_player = pick(
        player,
        (
            "nick_name",
            "kid",
            "power",
            "town_center_level",
            "kills",
            "avatar_url",
        ),
    )
    public_player["alliance"] = pick(
        alliance, ("abbr", "name", "rank", "rank_label")
    )

    public_ranks = pick(
        ranks,
        (
            "power_rank",
            "kills_rank",
            "town_center_rank",
            "migrant_score",
            "migrant_rank",
            "mystic_trial",
            "mystic_rank",
        ),
    )
    public_ranks["leaderboards"] = [
        pick(
            board,
            (
                "name",
                "value",
                "value_label",
                "kingdom_rank",
                "kingdom_rank_label",
                "rank_type",
            ),
        )
        for board in ranks.get("leaderboards") or []
    ]

    public_heroes = [
        pick(
            hero,
            ("name", "level", "stars", "star_label", "icon", "position"),
        )
        for hero in heroes
    ]

    public_items = []
    for item in gear.get("items") or []:
        public_item = pick(
            item,
            (
                "slot",
                "name",
                "equipid",
                "quality",
                "tier",
                "star",
                "strength_level",
                "score",
                "combat",
                "icon",
            ),
        )
        public_item["gems"] = [pick(gem, ("slot", "id")) for gem in item.get("gems") or []]
        public_items.append(public_item)

    public_gear = pick(gear, ("hidden", "message"))
    public_gear["items"] = public_items
    return {
        "player": public_player,
        "ranks": public_ranks,
        "heroes": public_heroes,
        "gov_gear": public_gear,
    }


def unwrap_member(member: dict) -> tuple[str, dict]:
    raw = member.get("profile") if isinstance(member.get("profile"), dict) else member
    player = raw.get("player") or {}
    governor_id = (
        member.get("governor_id")
        or raw.get("governor_id")
        or player.get("governor_id")
        or player.get("fid")
    )
    if not governor_id or not player.get("nick_name"):
        raise ValueError("Alliance member is missing a governor ID or player name")
    return str(governor_id), raw


PHOTO_CODE = re.compile(r"/avatar/\d{4}/\d{2}/\d{2}/([A-Za-z0-9]{4,})_\d+\.")


def photo_code(profile: dict) -> str | None:
    match = PHOTO_CODE.search(((profile or {}).get("player") or {}).get("avatar_url") or "")
    return match.group(1) if match else None


def photo_match(raw_profile: dict, existing_rows: list[dict], claimed: set[int]) -> dict | None:
    code = photo_code(raw_profile)
    if not code:
        return None
    candidates = [
        row for row in existing_rows
        if int(row["public_id"]) not in claimed and photo_code(row.get("profile")) == code
    ]
    if len(candidates) != 1:
        return None
    old = (candidates[0].get("profile") or {}).get("player") or {}
    new = raw_profile.get("player") or {}
    for field in ("kills", "town_center_level"):
        if old.get(field) is not None and new.get(field) is not None and new[field] < old[field]:
            return None
    return candidates[0]


def player_profile(api_key: str, governor_id: str) -> dict:
    """One player by game ID, shaped like an alliance member's full profile."""
    query = urllib.parse.urlencode({"include": "base,heroes,ranks,gov_gear", "wait": "30", "max_age": "3600"})
    request = urllib.request.Request(
        f"{PLAYER_URL}/{urllib.parse.quote(governor_id)}?{query}",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "User-Agent": "BRO-671-roster-refresh/1.0",
        },
    )
    payload = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                status = response.status
                retry_after = response.headers.get("Retry-After")
                body = json.load(response) if status == 200 else None
        except urllib.error.HTTPError as error:
            if error.code == 429 and attempt < 3:
                # The alliance download uses up the current minute; wait as asked and retry.
                header = error.headers.get("Retry-After") or ""
                wait = min(int(header) + 2 if header.isdigit() else 62, 75)
                print(f"Pinned player lookup: rate limited, retrying in {wait}s (attempt {attempt + 1}).")
                time.sleep(wait)
                continue
            detail = error.read(300).decode("utf-8", "replace").replace(governor_id, "<id>")
            raise RuntimeError(f"MightPulse returned HTTP {error.code} for a pinned player: {detail}") from None
        if status == 200:
            payload = body
            break
        # 202: MightPulse is still looking the player up; wait as asked and try again.
        wait = min(int(retry_after) if (retry_after or "").isdigit() else 20, 45)
        print(f"Pinned player lookup: HTTP {status}, retrying in {wait}s (attempt {attempt + 1}).")
        time.sleep(wait)
    if payload is None:
        raise RuntimeError("MightPulse was still looking up a pinned player after 4 attempts")
    player = payload.get("player") or {}
    if not player.get("nick_name"):
        raise RuntimeError("MightPulse returned no player name for a pinned player")
    return {
        "player": player,
        "ranks": payload.get("ranks") or player.get("ranks") or {},
        "heroes": payload.get("heroes") or player.get("heroes") or [],
        "gov_gear": payload.get("gov_gear") or player.get("gov_gear") or {},
    }


def identity_key(identity_secret: str, governor_id: str) -> str:
    digest = hmac.new(
        identity_secret.encode("utf-8"), governor_id.encode("ascii"), hashlib.sha256
    ).hexdigest()
    return f"h1_{digest}"


def updated_name_history(prior: dict, name: str, seen: str) -> list[dict]:
    """Keep every name a player has had, oldest first; the last entry is the current name."""
    history = [dict(entry) for entry in prior.get("name_history") or [] if entry.get("name")]
    if not history:
        old = ((prior.get("profile") or {}).get("player") or {}).get("nick_name")
        if old and old != name:
            history.append({"name": old, "first_seen": None})
    if not history or history[-1]["name"] != name:
        history.append({"name": name, "first_seen": seen})
    return history


def alliance_info(payload: dict) -> dict:
    alliance = payload.get("alliance") or {}
    return pick(
        alliance,
        ("name", "abbr", "kid", "power", "count", "leader_name", "power_rank"),
    )


def main() -> int:
    api_key = os.environ.get("MIGHTPULSE_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("MIGHTPULSE_API_KEY is not configured")
    identity_secret = os.environ.get("ROSTER_IDENTITY_KEY", "").strip()
    if not identity_secret:
        raise RuntimeError("ROSTER_IDENTITY_KEY is not configured")

    existing = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    payload = api_get(api_key)
    members = payload.get("members") or payload.get("players") or []
    if len(members) < MINIMUM_ROSTER_SIZE:
        raise RuntimeError(
            f"Refusing to replace the roster with only {len(members)} API members"
        )

    existing_rows = existing.get("players") or []
    by_identity = {
        row["identity_key"]: row
        for row in existing_rows
        if row.get("identity_key")
    }
    by_name: dict[str, list[dict]] = {}
    for row in existing_rows:
        name = (row.get("profile") or {}).get("player", {}).get("nick_name")
        if name:
            by_name.setdefault(name, []).append(row)

    seen_today = datetime.now(timezone.utc).date().isoformat()
    next_public_id = max((int(row.get("public_id") or 0) for row in existing_rows), default=0) + 1
    refreshed: list[dict] = []
    superseded_public_ids: set[int] = set()
    added = 0

    # Pinned players stay BRO members even while they are outside the alliance.
    pinned_ids = [value.strip() for value in os.environ.get("PINNED_BRO_GOVERNOR_IDS", "").split(",") if value.strip()]
    entries = [(*unwrap_member(member), False) for member in members]  # (governor_id, profile, outside_alliance)
    in_alliance = {governor_id for governor_id, _, _ in entries}
    pinned_outside = 0
    for governor_id in pinned_ids:
        if governor_id in in_alliance:
            continue
        try:
            entries.append((governor_id, player_profile(api_key, governor_id), True))
            pinned_outside += 1
        except Exception as error:  # keep the refresh going; the prior row is kept below
            print(f"Pinned player lookup failed: {error}; keeping the last known record.")

    # Pass 1: stable identity key, the transitional key, then a unique exact name.
    claimed: set[int] = set()
    matches: list[dict | None] = []
    for governor_id, raw_profile, _ in entries:
        key = identity_key(identity_secret, governor_id)
        transitional_key = identity_key(api_key, governor_id)
        name = raw_profile["player"]["nick_name"]
        prior = by_identity.get(key)
        transitional_prior = by_identity.get(transitional_key)
        if prior is not None and transitional_prior is not None and transitional_prior is not prior:
            superseded_public_ids.add(int(transitional_prior["public_id"]))
        if prior is None:
            prior = transitional_prior
        if prior is None and len(by_name.get(name, [])) == 1 and int(by_name[name][0]["public_id"]) not in claimed:
            prior = by_name[name][0]
        if prior is not None:
            claimed.add(int(prior["public_id"]))
        matches.append(prior)

    # Pass 2: players returning under a new name, matched by the code in their photo's
    # file name (it stays the same when a player changes photo), only to a record no one
    # else claimed, and only if kills and Town Center have not gone down.
    for index, (governor_id, raw_profile, _) in enumerate(entries):
        if matches[index] is not None:
            continue
        prior = photo_match(raw_profile, existing_rows, claimed)
        if prior is not None:
            claimed.add(int(prior["public_id"]))
            matches[index] = prior
            print(f"Linked a returning player to Ref #{prior['public_id']} by photo code.")

    for (governor_id, raw_profile, outside), prior in zip(entries, matches):
        pinned = governor_id in pinned_ids
        key = identity_key(identity_secret, governor_id)
        name = raw_profile["player"]["nick_name"]
        if prior is None:
            public_id = next_public_id
            next_public_id += 1
            prior = {}
            added += 1
        else:
            public_id = int(prior["public_id"])

        origin = "BRO" if pinned else ("INK" if prior.get("origin") == "INK" else "BRO")
        row = {
            "public_id": public_id,
            "identity_key": key,
            "origin": origin,
            "membership": "current",
            "profile": sanitize_profile(raw_profile),
            "name_history": updated_name_history(prior, name, seen_today),
            "swordland": bool(prior.get("swordland") or prior.get("swordland_role")),
            "swordland_role": prior.get("swordland_role") or "",
        }
        if pinned:
            row["pinned"] = True
        if outside:
            print(f"Kept pinned BRO member Ref #{public_id} (outside the alliance this week).")
        refreshed.append(row)

    current_ids = {row["public_id"] for row in refreshed}
    former_count = 0
    guest_count = 0
    for prior in existing_rows:
        public_id = int(prior["public_id"])
        if public_id in current_ids or public_id in superseded_public_ids:
            continue
        row = dict(prior)
        if row.get("pinned"):
            refreshed.append(row)
            continue
        if row.get("origin") == "INK":
            row["membership"] = "guest"
            guest_count += 1
        else:
            row["membership"] = "former"
            row["swordland"] = False
            row["swordland_role"] = ""
            former_count += 1
        refreshed.append(row)

    refreshed.sort(key=lambda row: int(row["public_id"]))
    alliance = alliance_info(payload)
    if not alliance:
        alliance = (existing.get("alliance_roster") or {}).get("alliance") or {}

    output = {
        "retrieved_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "source": "MightPulse authorized API — privacy-filtered public fields",
        "request": {
            "kingdom": 671,
            "alliance": "BRO",
            "include": ["info", "members_full"],
        },
        "alliance_roster": {"alliance": alliance},
        "refresh_meta": {
            "current_bro": len(members),
            "tracked_ink_guests": guest_count,
            "former_bro": former_count,
            "new_players": added,
            "pinned_outside_alliance": pinned_outside,
        },
        "origin_tags": {
            "BRO": [
                row["public_id"]
                for row in refreshed
                if row.get("origin") == "BRO" and row.get("membership") != "former"
            ],
            "INK": [row["public_id"] for row in refreshed if row.get("origin") == "INK"],
            "EX_BRO": [
                row["public_id"]
                for row in refreshed
                if row.get("membership") == "former"
            ],
        },
        "players": refreshed,
    }
    DATA_PATH.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        f"Refreshed {len(members)} current BRO; added {added}; "
        f"retained {guest_count} INK guests and {former_count} former BRO."
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"Roster refresh failed: {error}", file=sys.stderr)
        raise SystemExit(1)
