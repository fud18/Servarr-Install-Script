# Arr library classifier

One Python 3 script can tag any number of Radarr and Sonarr instances. Tags are attached to library entries, which lets you use them in Arr filters. Radarr tagging is per movie. Sonarr tagging is per series, so a single holiday episode does not create a tag on its series.

TMDB supplies genres, production-style keywords, U.S. ratings, and theatrical release dates. Movies are matched by their TMDB ID. Sonarr series are matched by their TVDB ID through TMDB. If a series cannot be matched uniquely or a metadata request fails, the script reports the title and leaves its existing tags in place.

| Category | Example tags |
| --- | --- |
| Genre | `genre-horror` |
| Holiday premise | `holiday-christmas` |
| Production style | `genre-anime`, `genre-stop-motion`, `genre-live-action`, `genre-concert-film`, `genre-standup`, `genre-silent-film` |
| U.S. movie certification | `mpaa-pg-13`, `mpaa-unrated`, `mpaa-unknown` |
| U.S. TV parental rating | `tv-14`, `tv-rating-unknown` |

Production styles use genre labels and require matching TMDB keywords. The animation genre uses TMDB's Animation genre with exclusions for known live-action hybrids and titles with live-action keywords. U.S. ratings are independent of the theatrical market setting. When multiple movie certifications exist, the classifier prefers a rated U.S. cut, then a theatrical release, then the earliest dated entry.

A full scan starts by detaching old `classify-collection-*` tags in bulk and deleting any now-unused collection labels. This runs before title metadata lookups. Other outdated tags, including former theme, decade, language, and format tags, are removed as titles are classified. A full scan renames legacy `classify-*` labels in the managed categories before checking title metadata, whenever the shorter name is available. If both labels exist, the scan applies the shorter tag to qualifying titles and detaches the old one. It deletes unused managed labels at startup and after assignment. Arr protects labels still referenced by titles or settings, including an old label when a shorter label already exists. Existing `keyword_tags` settings are ignored.

## Movie collection status

Radarr gets `collection-yes` when TMDB links the movie to a collection and `collection-no` when TMDB has no collection for it. Individual collection names do not generate labels. Sonarr does not get movie collection tags.

## Duplicate labels

A full scan merges `halloween` into `holiday-halloween`, `incinemas` and `intheaters-true` into `theatrical-release-yes`, and stand-up label variants into `genre-standup`. Existing assignments for those merges are carried forward. Christmas labels are rechecked against the holiday rules before assigning `holiday-christmas`. New holiday classifications use reviewed titles, explicit plot evidence, or per-title overrides. It also merges `physical` into `physical-media`, `intheaters-false` and older no-record and unknown theatrical labels into `theatrical-release-no`, and the scheduled theatrical label into `theatrical-release-yes`. The scan retargets auto-tagging outputs, and checks each old label immediately after merging it and deletes it when Arr reports it is unused.

## Holiday movies

A holiday earns a tag when it drives the central plot. A holiday scene, a December release, or even an entire story set during the holiday is insufficient on its own. The classifier uses reviewed TMDB movie IDs and exact titles. It also checks the Arr title, TMDB title, and original title for a holiday signal, then looks for a Christmas plot hook in the TMDB synopsis. Examples include a Christmas event the characters must save, a Christmas wish that changes the story, or a character reliving Christmas Eve. Add reviewed titles for any holiday using the per-title overrides below. A prior Christmas label does not qualify a movie. Run `arr-classifier-scan --christmas-only` to recheck existing Christmas-tagged titles, reviewed titles, and titles with Christmas or holiday wording, while updating only Christmas tags. A full scan prints a `Holiday review:` line with the TMDB ID for untagged movies whose titles contain Christmas, Xmas, Yuletide, Holiday, Holidays, or Holidaze.

A full rescan removes stale `holiday-*` tags. To migrate older plain tags such as `christmas`, add `"legacy_holiday_tags": ["christmas"]` inside the relevant instance in `config.json`. This detaches the exact listed tags from successfully checked titles and uses `holiday-*` for approved titles. Preview the migration with `--all --dry-run` before applying it.

## Theatrical history

The example checks all countries. Change `release_country` to an ISO country code such as `US` for theater history in that market. A planned theatrical release counts as yes whenever TMDB lists it as theatrical or limited theatrical, even without a date. A dated physical release earns `physical-media` once its release date arrives.

| Movie tag | Evidence |
| --- | --- |
| `theatrical-release-yes` | A theatrical or limited theatrical release is recorded, including a future or unspecified date, or a positive legacy theatrical tag was migrated. |
| `theatrical-release-no` | No theatrical release is recorded in the configured market. |

Review `theatrical-release-no` before using it as a removal shortlist because TMDB can omit theatrical dates. The classifier makes no changes to files, paths, or monitoring.

## Install

1. Put `classify.py` and `config.example.json` in a directory your Arr processes can see. Python 3 must be available to each process. For Docker, run Python inside each Arr container and mount the directory at a path visible in that container. The process needs write access to the directory to share a lock between simultaneous runs.
2. Copy `config.example.json` to `config.json`. Fill in the TMDB API **Read Access Token**, instance URLs, and API keys from **Settings → General** in each Arr. If an instance uses a URL base, include it in its URL. Use URLs reachable from the process running the script. In Docker, a loopback URL reaches only the current container. Remove unused entries or give each additional instance a unique name. Restrict access to the config when storing credentials there. For environment variables, replace `tmdb_token` with `tmdb_token_env` and `api_key` with `api_key_env`, setting each value to the name of the environment variable.
3. From a shell with access to the config and Arr URLs, preview a manual scan, then apply it.

```sh
python3 /path/to/classify.py --all --dry-run
python3 /path/to/classify.py --all
```

For each library, a manual scan works newest file import first. It reads one title's metadata, creates any missing labels it needs, and immediately applies its tags before moving to the next title. A dry run previews changes in the same order. Sonarr uses the latest episode file import for each series. Titles without a file import date follow, newest library addition first. Add `--instance movies` to scan just the configured instance called `movies`. Use `--config /path/to/config.json` if you store the config elsewhere. A scan continues through individual metadata failures and exits nonzero if any failed.

To check specific Radarr movies, use `--tmdb-id` once per movie, for example `arr-classifier-scan --tmdb-id 1578488 --tmdb-id 939541`. A targeted scan reports each movie's holiday tags after writing and skips library-wide cleanup.

## Connect automatic events

In each instance, go to **Settings → Connect → Add → Custom Script**. With one configured instance of each app type, point the connection directly to the executable `classify.py`. The script reads the event and library ID from Arr and processes only that entry. Use `--all` explicitly for a manual full scan.

- **Radarr** → Enable On Movie Added, On File Import, and On File Upgrade.
- **Sonarr** → Enable On Series Add, On File Import, and On File Upgrade. Choose On Import Complete instead of On File Import if you prefer to run once after a season pack completes.
- Both apps can also use On Grab or On Rename if desired. The **Test** button checks script invocation. Use a dry run to check API access and credentials.

When you have multiple instances of the same app, give each one its own executable wrapper. Point its Custom Script connection at that wrapper and adjust `movies` to match the relevant config entry.

```sh
#!/bin/sh
exec python3 /path/to/classify.py --config /path/to/config.json --instance movies
```

Run `chmod +x` on your script or wrapper. The classifier manages labels starting with `genre-`, `holiday-`, `genre-`, `release-`, or `mpaa-`, standard U.S. TV rating labels, the two collection status labels, and old `classify-*` labels. It also detaches explicitly configured `legacy_holiday_tags`. Repeated runs with the same metadata make no tag changes.

## Correct a title

In `config.json`, key movie overrides by `movie:TMDB_ID` and series overrides by `tvdb:TVDB_ID`. Supply tag names without the `classify-` prefix. For example, to add Christmas and remove Halloween on a specific movie:

```json
"overrides": {
  "movie:12345": {
    "add": ["holiday-christmas"],
    "remove": ["holiday-halloween"]
  }
}
```

The metadata provider and release type definitions are documented by [TMDB](https://developer.themoviedb.org/reference/movie-release-dates).
