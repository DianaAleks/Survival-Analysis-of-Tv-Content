
import csv
import gzip
import json
import os
import time
from datetime import datetime, timezone

import requests
from tqdm.auto import tqdm

# ==========================================
# 1. SETTINGS
# ==========================================

API_KEY = "137b27a7a8a139cce9440e233f8b21a7"

INPUT_FILE = "tv_series_ids_11_09_2026.json.gz"

RAW_FILE = "tmdb_tv_raw.jsonl"
CSV_FILE = "tmdb_tv_complete.csv"
ERROR_FILE = "tmdb_tv_errors.csv"

# None = every TV show in the export
MAX_SHOWS = None

# Conservative request pacing
REQUEST_DELAY = 0.3
MAX_RETRIES = 5

# ==========================================
# 2. COLUMNS TO EXTRACT
# ==========================================

FIELDS = [
    "id",
    "name",
    "original_name",
    "status",
    "type",
    "first_air_date",
    "last_air_date",
    "number_of_seasons",
    "number_of_episodes",
    "episode_run_time",
    "in_production",
    "popularity",
    "vote_average",
    "vote_count",
    "genres",
    "networks",
    "production_companies",
    "production_countries",
    "origin_country",
    "original_language",
    "languages",
    "spoken_languages",
    "created_by",
    "seasons",
    "last_episode_to_air",
    "next_episode_to_air",
    "content_ratings",
    "us_age_rating",
    "adult"
]

# ==========================================
# 3. LOAD TV SHOW IDS
# ==========================================

print("Loading TMDB TV series IDs...")

ids = []

with gzip.open(INPUT_FILE, "rt", encoding="utf-8") as f:
    for line in f:
        record = json.loads(line)
        ids.append(int(record["id"]))

# Remove duplicate IDs
ids = list(dict.fromkeys(ids))

if MAX_SHOWS is not None:
    ids = ids[:MAX_SHOWS]

print(f"Total shows selected: {len(ids):,}")

# ==========================================
# 4. RESUME PREVIOUS DOWNLOAD
# ==========================================

completed_ids = set()

if os.path.exists(RAW_FILE):
    print("Checking previously downloaded shows...")

    with open(RAW_FILE, "r", encoding="utf-8") as f:
        for line in f:
            try:
                record = json.loads(line)
                completed_ids.add(int(record["id"]))
            except (ValueError, KeyError, TypeError):
                continue

remaining_ids = [
    tv_id for tv_id in ids
    if tv_id not in completed_ids
]

print(f"Already downloaded: {len(completed_ids):,}")
print(f"Remaining: {len(remaining_ids):,}")

# ==========================================
# 5. API CONNECTION
# ==========================================

session = requests.Session()
session.params = {"api_key": API_KEY}

def fetch_tv_show(tv_id):

    url = f"https://api.themoviedb.org/3/tv/{tv_id}"

    for attempt in range(MAX_RETRIES):

        try:
            response = session.get(url, params={"append_to_response": "content_ratings"}, timeout=30)

            if response.status_code == 404:
                return None, "Not found"

            if response.status_code in (401, 403):
                response.raise_for_status()

            if response.status_code == 429:
                retry_after = response.headers.get(
                    "Retry-After", "10"
                )
                try:
                    wait = max(float(retry_after), 1)
                except ValueError:
                    wait = 10

                time.sleep(wait)
                continue

            if response.status_code >= 500:
                time.sleep(2 ** attempt)
                continue

            response.raise_for_status()
            return response.json(), None

        except requests.RequestException as e:
            if attempt == MAX_RETRIES - 1:
                return None, str(e)

            time.sleep(2 ** attempt)

    return None, "Maximum retries exceeded"

# ==========================================
# 6. CONVERT JSON TO CSV ROW
# ==========================================

def make_csv_row(show):
    row = {}

    for field in FIELDS:

        if field == "extraction_date":
            row[field] = show.get("extraction_date")

        elif field == "us_age_rating":
            ratings = show.get("content_ratings", {}).get("results", [])

            row[field] = next(
                (
                    item.get("rating")
                    for item in ratings
                    if item.get("iso_3166_1") == "US"
                ),
                None
            )

        else:
            value = show.get(field)

            if isinstance(value, (list, dict)):
                row[field] = json.dumps(
                    value, ensure_ascii=False
                )
            else:
                row[field] = value

    return row

# ==========================================
# 7. DOWNLOAD ALL SHOWS
# ==========================================

# CSV can be rebuilt from the raw JSONL file.
# On resume, rebuild it to avoid missing rows.
if os.path.exists(RAW_FILE):
    with open(RAW_FILE, "r", encoding="utf-8") as raw, \
         open(CSV_FILE, "w", newline="", encoding="utf-8") as csvfile:

        writer = csv.DictWriter(csvfile, fieldnames=FIELDS)
        writer.writeheader()

        for line in raw:
            try:
                show = json.loads(line)
                writer.writerow(make_csv_row(show))
            except (ValueError, TypeError):
                continue

with open(RAW_FILE, "a", encoding="utf-8") as raw_file, \
     open(CSV_FILE, "a", newline="", encoding="utf-8") as csv_file, \
     open(ERROR_FILE, "a", newline="", encoding="utf-8") as error_file:

    csv_writer = csv.DictWriter(
        csv_file, fieldnames=FIELDS
    )

    error_writer = csv.writer(error_file)

    if csv_file.tell() == 0:
        csv_writer.writeheader()

    if error_file.tell() == 0:
        error_writer.writerow(["id", "error"])

    success_count = 0
    error_count = 0

    for tv_id in tqdm(
        remaining_ids,
        desc="Downloading TMDB TV shows"
    ):

        show, error = fetch_tv_show(tv_id)

        if show is not None:

            # Save complete API response
            show["extraction_date"] = datetime.now(
                timezone.utc
            ).isoformat()

            raw_file.write(
                json.dumps(show, ensure_ascii=False)
                + "\n"
            )

            # Save research-friendly CSV
            csv_writer.writerow(make_csv_row(show))

            success_count += 1

        else:
            error_writer.writerow([tv_id, error])
            error_count += 1

            if error and (
                "401" in error or "403" in error
            ):
                raise RuntimeError(
                    "Authentication or access error. "
                    "Check your API key."
                )

        # Save progress after every show
        raw_file.flush()
        csv_file.flush()
        error_file.flush()

        time.sleep(REQUEST_DELAY)

# ==========================================
# 8. SUMMARY
# ==========================================

print("\n========== COMPLETE ==========")
print(f"Successfully downloaded this run: {success_count:,}")
print(f"Failed this run: {error_count:,}")
print(f"Previously downloaded: {len(completed_ids):,}")

print("\nFiles created:")
print(RAW_FILE)
print(CSV_FILE)
print(ERROR_FILE)
