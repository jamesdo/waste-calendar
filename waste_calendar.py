#!/usr/bin/env python3
"""Export a Recycle Coach pickup schedule as an .ics calendar.

Uses the undocumented API behind the Recycle Coach web app. Standard library only.
"""

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

CITY_URL = "https://api-city.recyclecoach.com/city/search"
API_URL = "https://{region}-web.apigw.recyclecoach.com/zone-setup/{path}"
MIN_SUPPORTED_STAGE = 3  # Below this, the city is listed but has no schedule.
ZONE_VARIABLES = {
    "region": "RECYCLE_COACH_REGION",
    "project_id": "RECYCLE_COACH_PROJECT_ID",
    "district_id": "RECYCLE_COACH_DISTRICT_ID",
    "zone_id": "RECYCLE_COACH_ZONE_ID",
}

DAY = dt.timedelta(days=1)
SEASON_MIN_RUN = 4  # Consecutive days that mark a title as a season.
SEASON_MAX_GAP = DAY * 5  # Bridges weekends and holidays within a season.

# Clearer names for titles that don't say what to put out.
LABELS = {
    "Fibers": "Fibers (paper, cardboard)",
    "Commingled": "Commingled (plastic, glass, metal)",
}

ABBREVIATIONS = {
    "street": "st", "avenue": "ave", "road": "rd", "drive": "dr", "lane": "ln",
    "boulevard": "blvd", "court": "ct", "place": "pl", "terrace": "ter",
    "circle": "cir", "parkway": "pkwy", "highway": "hwy", "square": "sq",
    "crescent": "cres", "trail": "trl",
    "north": "n", "south": "s", "east": "e", "west": "w",
    "northeast": "ne", "northwest": "nw", "southeast": "se", "southwest": "sw",
}


def get_json(url, **params):
    request = urllib.request.Request(
        f"{url}?{urllib.parse.urlencode(params)}",
        headers={"User-Agent": "waste-calendar/1.0", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        # `url` excludes the query string, which can hold an address or zone.
        sys.exit(f"Recycle Coach request failed ({url}): {error}")


# Finding the zone for an address


def find_zone(street, city, state):
    record = find_city(city, state)
    region = record.get("apigw_prefix") or "us"
    project_id, district_id = str(record["project_id"]), str(record["district_id"])
    zone_id = find_zone_id(region, project_id, district_id, street)
    return dict(region=region, project_id=project_id, district_id=district_id, zone_id=zone_id)


def find_city(city, state):
    results = get_json(CITY_URL, term=f"{city}, {state}")
    supported = [c for c in results if float(c["stage"]) >= MIN_SUPPORTED_STAGE]
    exact = [c for c in supported if c["city_nm"].strip().lower() == city.strip().lower()]
    matches = exact or supported
    if len(matches) == 1:
        return matches[0]
    if matches:
        options = "\n  ".join(c["value"] for c in matches)
        sys.exit(f"More than one city matches; be more specific:\n  {options}")
    if results:
        sys.exit(f"Recycle Coach lists {city} but doesn't publish a schedule for it.")
    sys.exit(f"Recycle Coach has no city matching '{city}, {state}'.")


def find_zone_id(region, project_id, district_id, street):
    data = get_json(
        API_URL.format(region=region, path="address/single"),
        sku=project_id, district=district_id, prompt="undefined", term=street,
    )
    results = (data.get("results") if isinstance(data, dict) else None) or []
    if results:
        zone_ids = {
            "-".join(["zone", *map(str, r["zones"].values())])
            for r in results
            if normalize(r["address"]) == normalize(street)
        }
        if len(zone_ids) == 1:
            return zone_ids.pop()
        exit_with_addresses(street, results)

    # Some cities have no address list and look zones up by coordinates instead.
    location = {"project_id": project_id, "district_id": district_id}
    places = get_json(API_URL.format(region=region, path="address/geo"), address=street, **location)
    places = places if isinstance(places, list) else []
    matches = [p for p in places if normalize(p["address"]) == normalize(street)]
    if len(matches) != 1:
        exit_with_addresses(street, places)
    zones = get_json(
        API_URL.format(region=region, path="address/geo/zone"),
        lat=matches[0]["lat"], lng=matches[0]["lng"], **location,
    )
    if not isinstance(zones, list) or not zones:
        sys.exit("Recycle Coach found the address but has no pickup zone for it.")
    # One zone per prompt, as the web app does.
    by_prompt = {z["prompt_id"]: f"z{z['zone_id']}" for z in zones}
    return "-".join(["zone", *by_prompt.values()])


def normalize(address):
    """'2242 Grinstead Drive, Louisville' -> '2242 grinstead dr'"""
    words = re.sub(r"[^\w\s-]", "", address.split(",")[0].lower()).split()
    return " ".join(ABBREVIATIONS.get(word, word) for word in words)


def exit_with_addresses(street, results):
    if not results:
        sys.exit(f"No address found for '{street}'.")
    options = "\n  ".join(dict.fromkeys(r["address"] for r in results[:10]))
    sys.exit(f"No single exact match for '{street}'. Closest addresses:\n  {options}")


# Fetching the schedule


def fetch_pickups(zone, start, include_events=False):
    """Return {date: {title: was_rescheduled}} from `start` onward."""
    definitions = get_zone_data(zone, "zone/collections", lang_cd="en_US")
    schedule = get_zone_data(zone, "zone/schedules")
    types = (definitions.get("collection") or definitions["collections"])["types"]

    pickups = {}
    for year in schedule["DATA"]:
        for month in year["months"]:
            for day in month["events"]:
                date = dt.date.fromisoformat(day["date"])
                if date < start:
                    continue
                for item in day["collections"]:
                    if item["status"] == "is_none":  # Cancelled, e.g. for a holiday.
                        continue
                    kind = types[f"collection-{item['id']}"]
                    if kind.get("defaultType") == "EVENT" and not include_events:
                        continue
                    title = kind["title"].strip()
                    title = LABELS.get(title, title)
                    pickups.setdefault(date, {})[title] = item["status"] == "is_change"
    if not pickups:
        sys.exit("No upcoming pickups found.")
    return pickups


def get_zone_data(zone, path, **params):
    data = get_json(
        API_URL.format(region=zone["region"], path=path),
        project_id=zone["project_id"], district_id=zone["district_id"],
        zone_id=zone["zone_id"], **params,
    )
    # Errors come back as a bare string with HTTP 200.
    if not isinstance(data, dict):
        sys.exit(f"Recycle Coach has no data for this zone ({path}): {data}")
    return data


# Building the calendar


def build_ics(pickups):
    """Render pickups, one event per day, with day-by-day seasons merged."""
    regular, seasons = split_seasons(pickups)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//waste-calendar//EN",
        "CALSCALE:GREGORIAN", "X-WR-CALNAME:Waste Collection",
    ]
    for date, items in sorted(regular.items()):
        moved = ", ".join(title for title, rescheduled in items.items() if rescheduled)
        note = f"Moved from the usual day: {moved}" if moved else ""
        lines += build_event(f"{date:%Y%m%d}", stamp, date, date, " + ".join(items), note)
    for title, first, last in seasons:
        slug = re.sub(r"\W+", "-", title.lower())
        lines += build_event(f"{first:%Y%m%d}-{slug}", stamp, first, last, f"{title} (season)")
    lines.append("END:VCALENDAR")
    return "\r\n".join(map(fold, lines)) + "\r\n"


def split_seasons(pickups):
    """Separate seasons (e.g. leaf collection) that are listed as every weekday.

    Returns (regular pickups, [(title, first day, last day)]).
    """
    dates_by_title = {}
    for date in sorted(pickups):
        for title in pickups[date]:
            dates_by_title.setdefault(title, []).append(date)

    seasons = []
    for title, dates in dates_by_title.items():
        if not any(all(d + DAY * n in dates for n in range(SEASON_MIN_RUN)) for d in dates):
            continue
        first = last = dates[0]
        for date in dates[1:]:
            if date - last > SEASON_MAX_GAP:
                seasons.append((title, first, last))
                first = date
            last = date
        seasons.append((title, first, last))

    seasonal = {title for title, _, _ in seasons}
    regular = {}
    for date, items in pickups.items():
        kept = {title: moved for title, moved in items.items() if title not in seasonal}
        if kept:
            regular[date] = kept
    return regular, seasons


def build_event(uid, stamp, first, last, summary, description=""):
    lines = [
        "BEGIN:VEVENT",
        f"UID:{uid}@waste-calendar",
        f"DTSTAMP:{stamp}",
        f"DTSTART;VALUE=DATE:{first:%Y%m%d}",
        f"DTEND;VALUE=DATE:{last + DAY:%Y%m%d}",  # Exclusive.
        f"SUMMARY:{escape(summary)}",
        "TRANSP:TRANSPARENT",
    ]
    if description:
        lines.append(f"DESCRIPTION:{escape(description)}")
    return [*lines, "END:VEVENT"]


def escape(text):
    return re.sub(r"([\\;,])", r"\\\1", text).replace("\n", "\\n")


def fold(line):
    """RFC 5545: lines are at most 75 bytes; continuations start with a space."""
    parts, current = [], ""
    for char in line:
        if len((current + char).encode()) > 75:
            parts.append(current)
            current = " "
        current += char
    return "\r\n".join([*parts, current])


def zone_from_environment():
    missing = [name for name in ZONE_VARIABLES.values() if not os.environ.get(name)]
    if missing:
        sys.exit(f"Missing environment variables: {', '.join(missing)}")
    return {key: os.environ[name] for key, name in ZONE_VARIABLES.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    find = commands.add_parser("find-zone", help="print the zone settings for an address")
    find.add_argument("--street", required=True)
    find.add_argument("--city", required=True)
    find.add_argument("--state", required=True, help="state or province")

    export = commands.add_parser(
        "export", help="write the .ics file, reading the zone from RECYCLE_COACH_* variables"
    )
    export.add_argument("--output", type=pathlib.Path, default="waste-calendar.ics")
    export.add_argument("--include-events", action="store_true",
                        help="also include city events such as drop-off days")
    args = parser.parse_args()

    if args.command == "find-zone":
        zone = find_zone(args.street, args.city, args.state)
        for key, name in ZONE_VARIABLES.items():
            print(f"{name}={zone[key]}")
        return

    pickups = fetch_pickups(zone_from_environment(), dt.date.today(), args.include_events)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(build_ics(pickups), encoding="utf-8", newline="")
    print(f"Wrote {len(pickups)} pickup days to {args.output}")


if __name__ == "__main__":
    main()
