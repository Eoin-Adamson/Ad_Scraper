#!/usr/bin/env python3
"""
Facebook Ad Library — Scrape via Apify then immediately download images.

Usage:
    python scrape_and_download.py
    python scrape_and_download.py --last-run   # skip scrape, use most recent run's dataset
    python scrape_and_download.py --dataset-id <id>  # download from a specific dataset ID
"""

import argparse
import json
import re
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path

# ── Configure these ────────────────────────────────────────────────────────────
# Set APIFY_TOKEN in your environment: export APIFY_TOKEN=apify_api_...
import os as _os
APIFY_TOKEN  = _os.environ.get("APIFY_TOKEN", "")
ACTOR_ID     = "practicaltools/facebook-ad-library-scraper"  # ← change if different

# Input sent to the actor on each run — adjust to your search
ACTOR_INPUT  = {
    "country": "IE",
    "searchTerms": ["Denis O'Brien"],
    "adType": "ALL",
    "activeStatus": "ALL",
    "mediaType": "ALL",
    "searchType": "KEYWORD_EXACT_PHRASE",
}

OUTPUT_DIR   = Path("ad_images")
JSON_DIR     = Path("ad_data")
DELAY        = 0.3   # seconds between image requests
TIMEOUT      = 15
MAX_RETRIES  = 2
POLL_INTERVAL = 10   # seconds between run-status polls
# ───────────────────────────────────────────────────────────────────────────────

BASE = "https://api.apify.com/v2"
HEADERS_DL = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.facebook.com/",
}


# ── Apify helpers ──────────────────────────────────────────────────────────────

def apify_get(path: str) -> dict:
    url = f"{BASE}{path}{'&' if '?' in path else '?'}token={APIFY_TOKEN}"
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def apify_post(path: str, body: dict) -> dict:
    url = f"{BASE}{path}{'&' if '?' in path else '?'}token={APIFY_TOKEN}"
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def start_run() -> str:
    """Start a new actor run and return the run ID."""
    print(f"Starting actor run: {ACTOR_ID}")
    resp = apify_post(f"/acts/{ACTOR_ID}/runs", ACTOR_INPUT)
    run_id = resp["data"]["id"]
    print(f"Run started: {run_id}")
    return run_id


def wait_for_run(run_id: str) -> str:
    """Poll until run finishes; return dataset ID."""
    print(f"Waiting for run {run_id} to finish …")
    while True:
        resp = apify_get(f"/actor-runs/{run_id}")
        status = resp["data"]["status"]
        print(f"  Status: {status}", end="\r")
        if status == "SUCCEEDED":
            dataset_id = resp["data"]["defaultDatasetId"]
            print(f"\nRun succeeded. Dataset: {dataset_id}")
            return dataset_id
        if status in ("FAILED", "TIMED-OUT", "ABORTED"):
            print(f"\nRun ended with status: {status}")
            sys.exit(1)
        time.sleep(POLL_INTERVAL)


def get_last_run_dataset() -> str:
    """Return the dataset ID from the most recent successful run."""
    resp = apify_get(f"/acts/{ACTOR_ID}/runs?status=SUCCEEDED&limit=1&desc=1")
    items = resp["data"]["items"]
    if not items:
        print("No successful runs found.")
        sys.exit(1)
    dataset_id = items[0]["defaultDatasetId"]
    run_id     = items[0]["id"]
    print(f"Using last successful run: {run_id} → dataset: {dataset_id}")
    return dataset_id


def fetch_dataset(dataset_id: str) -> list[dict]:
    """Download full dataset items from Apify."""
    print(f"Fetching dataset {dataset_id} …")
    url = f"{BASE}/datasets/{dataset_id}/items?token={APIFY_TOKEN}&limit=99999&clean=true"
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=60) as r:
        items = json.loads(r.read())
    print(f"Fetched {len(items)} ads.")
    return items


def save_json(ads: list[dict], dataset_id: str):
    JSON_DIR.mkdir(exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    path = JSON_DIR / f"dataset_{dataset_id}_{ts}.json"
    path.write_text(json.dumps(ads, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"JSON saved to: {path}")
    return path


# ── Image extraction / download ────────────────────────────────────────────────

def safe_folder_name(name: str) -> str:
    name = name.strip() if name else "Unknown"
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = name.strip(". ")
    return name[:80] or "Unknown"


def extract_urls(ad: dict) -> list[dict]:
    page_name  = ad.get("page_name") or "Unknown"
    archive_id = ad.get("ad_archive_id", "unknown")
    snapshot   = ad.get("snapshot", {}) or {}
    results    = []

    def add(url: str, label: str):
        if url and str(url).startswith("http"):
            results.append({"page_name": page_name, "archive_id": archive_id,
                             "url": url, "label": label})

    for i, img in enumerate(snapshot.get("images", []) or []):
        add(img.get("original_image_url"), f"image_{i}")
        add(img.get("resized_image_url"),  f"image_{i}_resized")

    for i, vid in enumerate(snapshot.get("videos", []) or []):
        add(vid.get("video_preview_image_url"), f"video_{i}_thumb")

    for i, card in enumerate(snapshot.get("cards", []) or []):
        add(card.get("original_image_url"),        f"card_{i}_img")
        add(card.get("resized_image_url"),         f"card_{i}_resized")
        add(card.get("video_preview_image_url"),   f"card_{i}_vid_thumb")

    return results


def ext_from_url(url: str) -> str:
    suffix = Path(url.split("?")[0]).suffix.lower()
    return suffix if suffix in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".mp4"} else ".jpg"


def download_file(url: str, dest: Path) -> bool:
    for attempt in range(MAX_RETRIES + 1):
        try:
            req = urllib.request.Request(url, headers=HEADERS_DL)
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(resp.read())
            return True
        except urllib.error.HTTPError as e:
            if e.code in (403, 404, 410):
                return False
            if attempt < MAX_RETRIES:
                time.sleep(1)
        except Exception:
            if attempt < MAX_RETRIES:
                time.sleep(1)
    return False


def download_all_images(ads: list[dict]):
    all_items = []
    for ad in ads:
        all_items.extend(extract_urls(ad))

    # Deduplicate
    seen, unique = set(), []
    for item in all_items:
        if item["url"] not in seen:
            seen.add(item["url"])
            unique.append(item)

    print(f"\n{len(unique)} unique image URLs to download → {OUTPUT_DIR.resolve()}\n")
    ok = skip = fail = 0

    for i, item in enumerate(unique, 1):
        folder   = OUTPUT_DIR / safe_folder_name(item["page_name"])
        filename = f"{item['archive_id']}_{item['label']}{ext_from_url(item['url'])}"
        dest     = folder / filename

        if dest.exists():
            skip += 1
            continue

        success = download_file(item["url"], dest)
        if success:
            ok += 1
            status = "✓"
        else:
            fail += 1
            status = "✗"

        print(f"[{i:4d}/{len(unique)}] {status}  {item['page_name'][:35]:<35}  {filename[:50]}")
        time.sleep(DELAY)

    print(f"\n{'─'*60}")
    print(f"Done.  Downloaded: {ok}  |  Skipped (exists): {skip}  |  Failed: {fail}")
    print(f"Images saved to: {OUTPUT_DIR.resolve()}")


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Scrape Facebook Ad Library via Apify and download images immediately.")
    group  = parser.add_mutually_exclusive_group()
    group.add_argument("--last-run",    action="store_true", help="Skip scrape; use most recent successful run")
    group.add_argument("--dataset-id",  metavar="ID",        help="Skip scrape; download from this Apify dataset ID")
    args = parser.parse_args()

    if args.dataset_id:
        dataset_id = args.dataset_id
    elif args.last_run:
        dataset_id = get_last_run_dataset()
    else:
        run_id     = start_run()
        dataset_id = wait_for_run(run_id)

    ads      = fetch_dataset(dataset_id)
    json_path = save_json(ads, dataset_id)
    download_all_images(ads)


if __name__ == "__main__":
    main()
