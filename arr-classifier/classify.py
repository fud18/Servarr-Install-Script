#!/usr/bin/env python3
"""Classify Radarr movies and Sonarr series with TMDB metadata."""
import argparse
from datetime import date, datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


LEGACY_PREFIX = "classify-"
MANAGED_PREFIXES = ("genre-", "holiday-", "style-", "release-", "theatrical-", "mpaa-")
COLLECTION_PREFIX = "collection-"
COLLECTION_TAGS = {"collection-yes", "collection-no"}
TAG_ALIASES = {
    "christmas": "holiday-christmas",
    "halloween": "holiday-halloween",
    "incinemas": "theatrical-release-yes",
    "intheaters-true": "theatrical-release-yes",
    "intheaters-false": "theatrical-release-no",
    "release-theatrical": "theatrical-release-yes",
    "release-limited-theatrical": "theatrical-release-yes",
    "theatrical-verified": "theatrical-release-yes",
    "release-theatrical-scheduled": "theatrical-release-yes",
    "release-no-theatrical-record": "theatrical-release-no",
    "release-theatrical-unknown": "theatrical-release-no",
    "physical": "physical-media",
}
MERGED_TAGS = frozenset(TAG_ALIASES.values()) | {"genre-standup"}
CHRISTMAS_TAG = "holiday-christmas"
CHRISTMAS_LABELS = {CHRISTMAS_TAG, "christmas", "classify-christmas", "classify-holiday-christmas"}
# Reviewed TMDB movie IDs whose plots revolve around the holiday.
HOLIDAY_MOVIES = {
    "christmas": {
        771,     # Home Alone
        772,     # Home Alone 2: Lost in New York
        5825,    # National Lampoon's Christmas Vacation
        8871,    # How the Grinch Stole Christmas
        10719,   # Elf
        508965,  # Klaus
        850,     # A Christmas Story
        5255,    # The Polar Express
        9021,    # The Santa Clause 2
        9279,    # Jingle All the Way
        9479,    # The Nightmare Before Christmas
        10426,   # Friday After Next
        10437,   # The Muppet Christmas Carol
        11395,   # The Santa Clause
        11881,   # Miracle on 34th Street (1947)
        13377,   # How the Grinch Stole Christmas! (1966)
        13675,   # Frosty the Snowman
        13767,   # The Santa Clause 3: The Escape Clause
        17979,   # A Christmas Carol (2009)
        24251,   # I Want a Dog for Christmas, Charlie Brown
        51052,   # Arthur Christmas
        287903,  # Krampus
        360920,  # The Grinch (2018)
        527435,  # The Christmas Chronicles
        654028,  # The Christmas Chronicles: Part Two
        736918,  # The Noel Diary
        1022964, # Candy Cane Lane
        939541,  # Christmas at the Kringles
        1485646, # The Christmas Heartbeat
        1578488, # Merry Christmas Aubrey Flint
        1599329, # All for Christmas
    },
    "halloween": {
        10439,   # Hocus Pocus
        23202,   # Trick 'r Treat
    },
    "easter": {50359},         # Hop
    "groundhog-day": {137},    # Groundhog Day
}
MOVIE_CERTIFICATIONS = {
    "G": "g", "PG": "pg", "PG-13": "pg-13", "R": "r", "NC-17": "nc-17",
    "X": "x", "GP": "gp", "M": "m", "M/PG": "m-pg",
    "NR": "unrated", "UR": "unrated", "NOT RATED": "unrated", "UNRATED": "unrated",
}
TV_CERTIFICATIONS = {"TV-Y", "TV-Y7", "TV-Y7-FV", "TV-G", "TV-PG", "TV-14", "TV-MA"}
STYLE_KEYWORDS = {
    "anime": {"anime"},
    "stop-motion": {"stop-motion", "stop-motion-animation", "claymation"},
    "live-action": {"live-action", "live-action-film"},
    "concert-film": {"concert-film", "concert-movie"},
    "silent-film": {"silent-film", "silent-movie", "silent-cinema"},
}
APPS = {
    "radarr": ("movie", "Movie", {"Grab", "MovieAdded", "Download", "Rename"}),
    "sonarr": ("series", "Series", {"Grab", "SeriesAdd", "Download", "Rename"}),
}


CHRISTMAS_TITLES = {
    "a-memorable-christmas",
    "ebenezer-scrooge-a-christmas-carol-horror",
    "frosty-nights-santa-fights",
    "in-a-holidaze",
    "santaphobia",
    "the-christmas-ornament-library",
    "the-fight-before-christmas",
}
CHRISTMAS_TITLE_WORDS = re.compile(r"\b(?:christmas|xmas|yuletide|holidays?|holidaze)\b", re.I)
CHRISTMAS_SIGNAL = re.compile(r"\b(?:christmas|xmas|yuletide|santa claus)\b", re.I)
CHRISTMAS_PLOT = re.compile(
    r"\b(?:save|saving|ruin|ruining|cancel|canceling|cancelling|steal|stealing|"
    r"bring back|restore|restoring) (?:the )?christmas\b"
    r"|\b(?:becom\w*|replac\w*|rescu\w*|sav\w*) santa(?: claus)?\b"
    r"|\bghosts? of christmas (?:past|present|future|yet to come)\b"
    r"|\b(?:christmas|holiday) (?:time loop|ornament library)\b"
    r"|\b(?:reliv\w*|repeat\w*) (?:the same )?christmas(?: eve| day)?\b"
    r"|\b(?:christmas|holiday) wish (?:comes?|came) true\b"
    r"|\b(?:christmas|holiday) wish (?:sends?|transports?|traps?|turns?)\b"
    r"|\b(?:deliver\w*|recover\w*|find\w*) (?:the |all the |a missing |a stolen )?"
    r"christmas (?:gifts?|presents?)\b"
    r"|\b(?:sav\w*|rescu\w*|reviv\w*|organiz\w*|organis\w*|plan\w*|"
    r"host\w*|enter\w*|win\w*|compet\w* (?:in|at))"
    r"(?: [\w'-]+){0,4} (?:christmas|holiday) "
    r"(?:pageant|parade|concert|festival|market|fundraiser|baking contest|"
    r"bake-off|bake off|decorating contest|tree lighting)\b",
    re.IGNORECASE,
)
MIXED_ANIMATION_MOVIES = {856, 6917}  # Who Framed Roger Rabbit and The Gate
LIVE_ACTION_KEYWORDS = {
    "live-action", "live-action-film", "live-action-and-animation",
    "live-action-animation", "live-action-animated-hybrid",
    "live-action-and-animated", "live-action-animated-film", "part-live-action",
}


def slug(value):
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def secret(settings, key):
    env = settings.get(f"{key}_env")
    value = os.environ.get(env) if env else settings.get(key)
    if not value:
        raise ValueError(f"Missing {env or key}")
    return value


class API:
    def __init__(self, base, headers):
        if not base.startswith(("http://", "https://")):
            raise ValueError("API URLs must begin with http:// or https://")
        self.base = base.rstrip("/")
        self.headers = headers

    def call(self, path, method="GET", body=None, **query):
        url = f"{self.base}/{path}"
        if query:
            url += "?" + urlencode(query)
        data = json.dumps(body).encode() if body is not None else None
        request = Request(url, data, self.headers, method=method)
        try:
            with urlopen(request, timeout=25) as response:
                payload = response.read()
        except HTTPError as error:
            raise ValueError(f"{method} {path}: HTTP {error.code}") from error
        except URLError as error:
            raise ValueError(f"{method} {path}: {error.reason}") from error
        return json.loads(payload) if payload else None


def release_tags(groups, country, today):
    # TMDB types 2 and 3 include scheduled theatrical releases. Type 5 is physical media.
    theatrical = False
    physical = False
    for group in groups:
        if country != "ALL" and group["iso_3166_1"] != country:
            continue
        for entry in group["release_dates"]:
            kind = entry["type"]
            if kind in {2, 3}:
                theatrical = True
            elif kind == 5 and entry.get("release_date"):
                physical |= date.fromisoformat(entry["release_date"][:10]) <= today
    tags = {"theatrical-release-yes" if theatrical else "theatrical-release-no"}
    if physical:
        tags.add("physical-media")
    return tags


def holiday_plot_tags(titles, overview):
    if any(slug(title) in CHRISTMAS_TITLES for title in titles):
        return {"holiday-christmas"}
    title_signals_holiday = any(CHRISTMAS_TITLE_WORDS.search(title) for title in titles)
    christmas_evidence = CHRISTMAS_SIGNAL.search(overview) or any(
        CHRISTMAS_SIGNAL.search(title) for title in titles
    )
    if title_signals_holiday and christmas_evidence and CHRISTMAS_PLOT.search(overview):
        return {"holiday-christmas"}
    return set()


def movie_certification(groups):
    # Prefer an actual U.S. rating to an unrated cut, then prefer theatrical dates.
    candidates = []
    for group in groups:
        if group["iso_3166_1"] != "US":
            continue
        for entry in group["release_dates"]:
            label = MOVIE_CERTIFICATIONS.get((entry.get("certification") or "").strip().upper())
            if label:
                candidates.append((
                    label == "unrated",
                    entry["type"] not in {2, 3},
                    entry.get("release_date") or "",
                    label,
                ))
    return "mpaa-" + (min(candidates)[-1] if candidates else "unknown")


def tv_certification(entries):
    for entry in entries:
        rating = (entry.get("rating") or "").strip().upper()
        if entry["iso_3166_1"] == "US" and rating in TV_CERTIFICATIONS:
            return rating.lower()
    return "tv-rating-unknown"


def metadata_tags(tmdb, config, app, item, inherited=()):
    if app == "radarr":
        source_id = int(item["tmdbId"])
        media = tmdb.call(f"movie/{source_id}", append_to_response="keywords,release_dates")
        keywords = media["keywords"]["keywords"]
        releases = media["release_dates"]["results"]
        tags = release_tags(releases, config["release_country"], date.today())
        tags.add(movie_certification(releases))
        tags.add("collection-yes" if media["belongs_to_collection"] else "collection-no")
        tags.update(f"holiday-{holiday}" for holiday, ids in HOLIDAY_MOVIES.items()
                    if source_id in ids)
        titles = (item.get("title") or "", media.get("title") or "", media.get("original_title") or "")
        tags.update(holiday_plot_tags(titles, media.get("overview") or ""))
        override_key = f"movie:{source_id}"
    else:
        source_id = int(item["tvdbId"])
        matches = tmdb.call(f"find/{source_id}", external_source="tvdb_id")["tv_results"]
        if len(matches) != 1:
            raise ValueError(f"TVDB {source_id}: expected one TMDB TV match, got {len(matches)}")
        media = tmdb.call(f"tv/{matches[0]['id']}", append_to_response="keywords,content_ratings")
        keywords = media["keywords"]["results"]
        tags = {tv_certification(media["content_ratings"]["results"])}
        override_key = f"tvdb:{source_id}"

    tags.update(f"genre-{slug(genre['name'])}" for genre in media["genres"])
    names = {slug(keyword["name"]) for keyword in keywords}
    tags.update(f"genre-{style}" for style, candidates in STYLE_KEYWORDS.items()
                if names.intersection(candidates))
    if names.intersection({"stand-up-comedy", "stand-up-special", "stand-up-comedy-special"}):
        tags.add("genre-standup")
    if app == "radarr" and "theatrical-release-yes" in inherited:
        tags.discard("theatrical-release-no")
    tags.update(set(inherited) - {"theatrical-release-no", CHRISTMAS_TAG})
    override = config.get("overrides", {}).get(override_key, {})
    tags.update(tag for tag in override.get("add", []) if not tag.startswith(COLLECTION_PREFIX))
    tags.difference_update(override.get("remove", []))
    if (app == "radarr" and source_id in MIXED_ANIMATION_MOVIES) or names & LIVE_ACTION_KEYWORDS:
        tags.discard("genre-animation")
    if any(not tag or slug(tag) != tag for tag in tags):
        raise ValueError("Tag names must use lowercase letters, digits, and hyphens")
    return tags


def canonical_label(label):
    bare = label.removeprefix(LEGACY_PREFIX)
    if "standup" in bare.replace("-", ""):
        return "genre-standup"
    if bare.startswith("style-") and bare[6:] in STYLE_KEYWORDS:
        return f"genre-{bare[6:]}"
    return TAG_ALIASES.get(bare, bare)


def is_merge_alias(label):
    canonical = canonical_label(label)
    return (canonical in MERGED_TAGS or label.removeprefix(LEGACY_PREFIX).startswith("style-")
            and canonical.removeprefix("genre-") in STYLE_KEYWORDS) and canonical != label


def merge_duplicate_tags(arr, endpoint, dry_run):
    media_key = "movieIds" if endpoint == "movie" else "seriesIds"
    details = arr.call("tag/detail")
    tag_ids = {tag["label"]: tag["id"] for tag in details}
    aliases = {tag["id"]: canonical_label(tag["label"]) for tag in details
               if is_merge_alias(tag["label"]) and tag["label"] not in CHRISTMAS_LABELS}
    if not aliases:
        return 0
    for label in sorted(set(aliases.values()) - tag_ids.keys()):
        if not dry_run:
            tag_ids[label] = arr.call("tag", "POST", {"label": label})["id"]

    # Retarget auto-tag outputs before detaching aliases so ARR won't recreate them.
    rule_ids = {rule_id for tag in details if tag["id"] in aliases
                for rule_id in tag.get("autoTagIds", [])}
    if rule_ids and not dry_run:
        for rule in arr.call("autotagging"):
            if rule["id"] not in rule_ids:
                continue
            updated = sorted({tag_ids[aliases[tag_id]] if tag_id in aliases else tag_id
                              for tag_id in rule["tags"]})
            if set(updated) != set(rule["tags"]):
                rule["tags"] = updated
                arr.call(f"autotagging/{rule['id']}", "PUT", rule)

    failed = 0
    for tag in details:
        if tag["id"] not in aliases:
            continue
        target = aliases[tag["id"]]
        title_ids = tag[media_key]
        if not dry_run:
            for start in range(0, len(title_ids), 100):
                batch = title_ids[start:start + 100]
                for mode, tag_id in (("add", tag_ids[target]), ("remove", tag["id"])):
                    arr.call(f"{endpoint}/editor", "PUT", {
                        media_key: batch, "tags": [tag_id], "applyTags": mode,
                    })
        action = "Would merge" if dry_run else "Merged"
        print(f"{action} {tag['label']} into {target} ({len(title_ids)} titles)", flush=True)
        if dry_run:
            continue
        try:
            current = arr.call(f"tag/detail/{tag['id']}")
            if current["label"] == tag["label"] and not delete_unused_tag(arr, media_key, current):
                print(f"Kept {tag['label']} because Arr still reports a reference", flush=True)
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"Could not delete merged tag {tag['label']}: {error}", file=sys.stderr, flush=True)
            failed += 1
    return failed


def managed_label(label):
    return (label.startswith(MANAGED_PREFIXES)
            or label.upper() in TV_CERTIFICATIONS
            or label == "tv-rating-unknown"
            or label in COLLECTION_TAGS
            or label == "physical-media")


def rename_legacy_tags(arr, tag_ids, dry_run, required=()):
    for old_label, tag_id in list(tag_ids.items()):
        if not old_label.startswith(LEGACY_PREFIX):
            continue
        label = old_label[len(LEGACY_PREFIX):]
        if label in tag_ids or not (managed_label(label) or label in required):
            continue
        if not dry_run:
            arr.call(f"tag/{tag_id}", "PUT", {"id": tag_id, "label": label})
        tag_ids[label] = tag_ids.pop(old_label)
        action = "Would rename" if dry_run else "Renamed"
        print(f"{action} {old_label} to {label}", flush=True)


def prepare_tags(arr, required, dry_run, migrate):
    tag_ids = {tag["label"]: tag["id"] for tag in arr.call("tag")}
    if migrate:
        rename_legacy_tags(arr, tag_ids, dry_run, required)
    missing = sorted(required - tag_ids.keys())
    if not dry_run:
        for label in missing:
            tag_ids[label] = arr.call("tag", "POST", {"label": label})["id"]
    return tag_ids


def sync_tags(arr, endpoint, item_id, desired, tag_ids, dry_run, legacy_holiday_tags=(),
              christmas_only=False):
    item = arr.call(f"{endpoint}/{item_id}")
    attached = set(item.get("tags", []))
    current = {
        label for label, tag_id in tag_ids.items()
        if tag_id in attached and (managed_label(label) or label.startswith(LEGACY_PREFIX)
                                   or label in legacy_holiday_tags or label in desired
                                   or (endpoint == "movie" and label in CHRISTMAS_LABELS))
    }
    if christmas_only:
        current &= CHRISTMAS_LABELS
    add = sorted(desired - current)
    remove = sorted(current - desired)
    if not add and not remove:
        return False
    if not dry_run:
        id_field = "movieIds" if endpoint == "movie" else "seriesIds"
        for mode, labels in (("add", add), ("remove", remove)):
            if labels:
                arr.call(f"{endpoint}/editor", "PUT", {
                    id_field: [item_id],
                    "tags": [tag_ids[label] for label in labels],
                    "applyTags": mode,
                })
    action = "would change" if dry_run else "updated"
    print(f"{item.get('title', item_id)} [{item_id}] {action} +{add} -{remove}", flush=True)
    return True


def remove_collection_tags(arr, endpoint, dry_run):
    media_key = "movieIds" if endpoint == "movie" else "seriesIds"
    prefix = LEGACY_PREFIX + COLLECTION_PREFIX
    collection_tags = [tag for tag in arr.call("tag/detail") if tag["label"].startswith(prefix)]
    if not collection_tags:
        return 0
    tag_ids = [tag["id"] for tag in collection_tags]
    title_ids = sorted({title_id for tag in collection_tags for title_id in tag[media_key]})
    if dry_run:
        print(f"Would detach collection tags from {len(title_ids)} titles", flush=True)
        return 0

    for start in range(0, len(title_ids), 100):
        arr.call(f"{endpoint}/editor", "PUT", {
            media_key: title_ids[start:start + 100],
            "tags": tag_ids,
            "applyTags": "remove",
        })
    print(f"Detached collection tags from {len(title_ids)} titles", flush=True)
    _, failed = prune_unused_tags(arr, endpoint, prefix=prefix)
    return failed


def delete_unused_tag(arr, media_key, tag):
    if tag.get(media_key) != []:
        return False
    if any(ids for key, ids in tag.items() if key.lower().endswith("ids")):
        return False
    arr.call(f"tag/{tag['id']}", "DELETE")
    print(f"Deleted unused tag {tag['label']}", flush=True)
    return True


def prune_unused_tags(arr, endpoint, prefix=None):
    media_key = "movieIds" if endpoint == "movie" else "seriesIds"
    removed = failed = 0
    for tag in arr.call("tag/detail"):
        label = tag["label"]
        eligible = (label.startswith(prefix) if prefix is not None
                    else (managed_label(label) or label.startswith(LEGACY_PREFIX)
                          or is_merge_alias(label)))
        if not eligible:
            continue
        try:
            removed += delete_unused_tag(arr, media_key, tag)
        except (OSError, ValueError) as error:
            print(f"Could not delete unused tag {label}: {error}", file=sys.stderr, flush=True)
            failed += 1
    return removed, failed


def event_context():
    # Arr uses a .NET StringDictionary, which lowercases environment keys.
    environment = {key.lower(): value for key, value in os.environ.items()}
    events = []
    for app, (_, subject, _) in APPS.items():
        event = environment.get(f"{app}_eventtype")
        if event:
            events.append((app, event, environment.get(f"{app}_{subject.lower()}_id")))
    if len(events) > 1:
        raise ValueError("Received multiple Arr event contexts")
    return events[0] if events else None


def import_time(value):
    if not value:
        return datetime.min.replace(tzinfo=timezone.utc)
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return timestamp if timestamp.tzinfo else timestamp.replace(tzinfo=timezone.utc)


def newest_first(arr, app, items):
    def sort_key(item):
        dates = []
        try:
            if app == "radarr":
                movie_file = item.get("movieFile") or {}
                if not movie_file and item.get("movieFileId"):
                    movie_file = arr.call(f"moviefile/{item['movieFileId']}") or {}
                dates = [movie_file.get("dateAdded")]
            elif (item.get("statistics") or {}).get("episodeFileCount") != 0:
                files = arr.call("episodefile", seriesId=item["id"])
                dates = [file.get("dateAdded") for file in files]
            newest = max(import_time(value) for value in dates if value) if any(dates) else None
        except (KeyError, OSError, ValueError) as error:
            print(f"{item.get('title', item['id'])}: cannot read import date: {error}",
                  file=sys.stderr, flush=True)
            newest = None
        return newest is not None, newest or import_time(item.get("added")), item["id"]

    return sorted(items, key=sort_key, reverse=True)


def run(config_path, args, event):
    config = json.loads(config_path.read_text())
    country = config["release_country"].upper()
    if country != "ALL" and not re.fullmatch("[A-Z]{2}", country):
        raise ValueError("release_country must be ALL or a two-letter country code")
    config["release_country"] = country
    tmdb = API("https://api.themoviedb.org/3", {
        "Authorization": "Bearer " + secret(config, "tmdb_token"),
        "Accept": "application/json",
    })
    instances = config["instances"]
    if args.instance and args.instance not in instances:
        raise ValueError(f"Unknown instance {args.instance!r}")
    chosen = {name: settings for name, settings in instances.items()
              if not args.instance or name == args.instance}
    if event:
        chosen = {name: settings for name, settings in chosen.items() if settings["app"] == event[0]}
        if len(chosen) != 1:
            raise ValueError("An event needs one matching instance. Set --instance in its hook.")
    if not chosen:
        raise ValueError("No Arr instances configured")
    requested = set(args.tmdb_id or [])
    christmas_only = args.christmas_only
    full_scan = not event and not requested and not christmas_only

    errors = 0
    lock_path = config_path.with_suffix(config_path.suffix + ".lock")
    for name, settings in chosen.items():
        if (requested or christmas_only) and settings["app"] != "radarr":
            print(f"{name}: skipped because this scan targets Radarr movies", flush=True)
            continue
        try:
            endpoint = APPS[settings["app"]][0]
            arr = API(settings["url"].rstrip("/") + "/api/v3", {
                "X-Api-Key": secret(settings, "api_key"),
                "Content-Type": "application/json",
            })
            if event:
                items = [arr.call(f"{endpoint}/{int(event[2])}")]
            elif requested:
                items = []
                for tmdb_id in sorted(requested):
                    matches = [item for item in arr.call(endpoint, tmdbId=tmdb_id)
                               if item.get("tmdbId") == tmdb_id]
                    if not matches:
                        print(f"{name}: TMDB {tmdb_id} is absent from this Radarr library",
                              file=sys.stderr, flush=True)
                        errors += 1
                    items.extend(matches)
                items = newest_first(arr, settings["app"], items)
            elif christmas_only:
                christmas_ids = {tag["id"] for tag in arr.call("tag")
                                 if tag["label"] in CHRISTMAS_LABELS}
                items = [item for item in arr.call(endpoint) if (
                    christmas_ids.intersection(item.get("tags", []))
                    or item.get("tmdbId") in HOLIDAY_MOVIES["christmas"]
                    or CHRISTMAS_TITLE_WORDS.search(item.get("title") or "")
                    or slug(item.get("title") or "") in CHRISTMAS_TITLES
                    or CHRISTMAS_TAG in config.get("overrides", {}).get(
                        f"movie:{item.get('tmdbId')}", {}).get("add", [])
                )]
                items = newest_first(arr, settings["app"], items)
            else:
                print(f"{name}: removing retired collection tags before classification", flush=True)
                with lock_path.open("a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    errors += remove_collection_tags(arr, endpoint, args.dry_run)
                    errors += merge_duplicate_tags(arr, endpoint, args.dry_run)
                    if not args.dry_run:
                        tag_ids = {tag["label"]: tag["id"] for tag in arr.call("tag")}
                        rename_legacy_tags(arr, tag_ids, args.dry_run)
                        removed, cleanup_failed = prune_unused_tags(arr, endpoint)
                        print(f"{name}: deleted {removed} unused tags before classification", flush=True)
                        errors += cleanup_failed
                items = arr.call(endpoint)
                print(f"{name}: ordering {len(items)} titles by newest file import", flush=True)
                items = newest_first(arr, settings["app"], items)
            inherited_labels = {
                tag["id"]: canonical_label(tag["label"]) for tag in arr.call("tag")
                if canonical_label(tag["label"]) in MERGED_TAGS
            }
        except (ValueError, OSError, KeyError) as error:
            print(f"{name}: {error}", file=sys.stderr, flush=True)
            errors += 1
            continue

        changed = failed = 0
        for index, item in enumerate(items, 1):
            if not event:
                print(f"{name} [{index}/{len(items)}] Checking {item.get('title', item['id'])}",
                      flush=True)
            try:
                inherited = {inherited_labels[tag_id] for tag_id in item.get("tags", [])
                             if tag_id in inherited_labels}
                desired = metadata_tags(tmdb, config, settings["app"], item, inherited)
                if christmas_only:
                    desired &= {CHRISTMAS_TAG}
                title = item.get("title") or ""
                if (not event and endpoint == "movie"
                        and not any(tag.startswith("holiday-") for tag in desired)
                        and CHRISTMAS_TITLE_WORDS.search(title)):
                    print(f"Holiday review: {title} (TMDB {item['tmdbId']})", flush=True)
                with lock_path.open("a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    tag_ids = prepare_tags(arr, desired, args.dry_run, migrate=full_scan)
                    changed += sync_tags(arr, endpoint, item["id"], desired, tag_ids, args.dry_run,
                                         settings.get("legacy_holiday_tags", []),
                                         christmas_only=christmas_only)
                    if requested or christmas_only:
                        holiday_tags = desired
                        if not args.dry_run:
                            attached = set(arr.call(f"{endpoint}/{item['id']}").get("tags", []))
                            holiday_tags = {label for label, tag_id in tag_ids.items()
                                            if tag_id in attached}
                            if ("holiday-christmas" in holiday_tags) != ("holiday-christmas" in desired):
                                raise ValueError("Radarr did not retain the expected Christmas tag")
                        action = "would have" if args.dry_run else "has"
                        status = ", ".join(sorted(tag for tag in holiday_tags
                                                  if tag.startswith("holiday-"))) or "no holiday tag"
                        print(f"{item.get('title', item['id'])} (TMDB {item['tmdbId']}) "
                              f"{action} {status}", flush=True)
            except (ValueError, OSError, KeyError, TypeError) as error:
                print(f"{name} {item.get('title', item.get('id'))}: {error}",
                      file=sys.stderr, flush=True)
                failed += 1
        if full_scan and not args.dry_run:
            try:
                with lock_path.open("a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    removed, cleanup_failed = prune_unused_tags(arr, endpoint)
                print(f"{name}: {removed} unused classifier tags deleted, "
                      f"{cleanup_failed} cleanup failures", flush=True)
                errors += cleanup_failed
            except (ValueError, OSError, KeyError, TypeError) as error:
                print(f"{name}: unused tag cleanup failed: {error}", file=sys.stderr, flush=True)
                errors += 1
        action = "would change" if args.dry_run else "changed"
        print(f"{name}: {len(items)} checked, {changed} {action}, {failed} failed", flush=True)
        errors += failed
    return int(errors > 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("config.json"))
    parser.add_argument("--instance", help="Limit to this configured instance")
    parser.add_argument("--all", action="store_true", help="Scan the full library, ignoring hook variables")
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without updating Arr")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--christmas-only", action="store_true",
                           help="Recheck Christmas tags in Radarr without changing other tags")
    selection.add_argument("--tmdb-id", action="append", type=int,
                        help="Scan only this Radarr movie by TMDB ID. Repeat for multiple IDs.")
    args = parser.parse_args()
    if args.tmdb_id and any(movie_id < 1 for movie_id in args.tmdb_id):
        parser.error("--tmdb-id requires positive movie IDs")
    try:
        manual = args.all or args.tmdb_id or args.christmas_only
        event = None if manual else event_context()
        if not manual and not event:
            raise ValueError("No Arr event detected. Use --all to run a manual full scan.")
        if event and event[1].lower() == "test":
            print("Arr custom script is executable")
            return 0
        if event and event[1] not in APPS[event[0]][2]:
            return 0
        if event and not event[2]:
            raise ValueError(f"{event[1]} event is missing a library ID")
        return run(args.config.resolve(), args, event)
    except (ValueError, OSError, KeyError, TypeError) as error:
        print(f"arr-classifier: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
