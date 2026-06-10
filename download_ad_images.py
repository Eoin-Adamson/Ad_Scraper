#!/usr/bin/env python3
"""
Facebook Ad Library Image Downloader
Downloads all images/thumbnails from scraped ad JSON data,
organised by advertiser/page name.
"""

import json
import os
import re
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path

# ── Configuration ──────────────────────────────────────────────────────────────
OUTPUT_DIR = Path("ad_images")
DELAY = 0.3          # seconds between requests (be polite)
TIMEOUT = 15         # request timeout in seconds
MAX_RETRIES = 2
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.facebook.com/",
}
# ───────────────────────────────────────────────────────────────────────────────


def safe_folder_name(name: str) -> str:
    """Convert a page name to a safe directory name."""
    name = name.strip() if name else "Unknown"
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = name.strip(". ")
    return name[:80] or "Unknown"


def extract_urls(ad: dict) -> list[dict]:
    """Extract all image/video-thumbnail URLs from one ad record."""
    page_name = ad.get("page_name") or "Unknown"
    archive_id = ad.get("ad_archive_id", "unknown")
    snapshot = ad.get("snapshot", {})
    results = []

    def add(url: str, label: str):
        if url and url.startswith("http"):
            results.append({
                "page_name": page_name,
                "archive_id": archive_id,
                "url": url,
                "label": label,
            })

    # Top-level images
    for i, img in enumerate(snapshot.get("images", [])):
        add(img.get("original_image_url"), f"image_{i}")
        add(img.get("resized_image_url"), f"image_{i}_resized")

    # Top-level videos (preview thumbnail only)
    for i, vid in enumerate(snapshot.get("videos", [])):
        add(vid.get("video_preview_image_url"), f"video_{i}_thumb")

    # Carousel / DCO cards
    for i, card in enumerate(snapshot.get("cards", [])):
        add(card.get("original_image_url"), f"card_{i}_img")
        add(card.get("resized_image_url"), f"card_{i}_resized")
        add(card.get("video_preview_image_url"), f"card_{i}_vid_thumb")

    return results


def download(url: str, dest: Path, retries: int = MAX_RETRIES) -> bool:
    """Download a URL to dest. Returns True on success."""
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(resp.read())
            return True
        except urllib.error.HTTPError as e:
            if e.code in (403, 404, 410):
                return False          # expired CDN link — skip silently
            if attempt < retries:
                time.sleep(1)
        except Exception:
            if attempt < retries:
                time.sleep(1)
    return False


def ext_from_url(url: str) -> str:
    path = url.split("?")[0]
    suffix = Path(path).suffix.lower()
    return suffix if suffix in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".mp4"} else ".jpg"


def main(json_path: str):
    print(f"Loading {json_path} …")
    with open(json_path, encoding="utf-8") as f:
        ads = json.load(f)

    print(f"Found {len(ads)} ads. Extracting URLs …")

    all_items = []
    for ad in ads:
        all_items.extend(extract_urls(ad))

    # Deduplicate by URL
    seen_urls = set()
    unique_items = []
    for item in all_items:
        if item["url"] not in seen_urls:
            seen_urls.add(item["url"])
            unique_items.append(item)

    print(f"Total unique image URLs: {len(unique_items)}")
    print(f"Saving to: {OUTPUT_DIR.resolve()}\n")

    ok = skip = fail = 0

    for i, item in enumerate(unique_items, 1):
        folder = OUTPUT_DIR / safe_folder_name(item["page_name"])
        filename = f"{item['archive_id']}_{item['label']}{ext_from_url(item['url'])}"
        dest = folder / filename

        if dest.exists():
            skip += 1
            continue

        success = download(item["url"], dest)
        if success:
            ok += 1
            status = "✓"
        else:
            fail += 1
            status = "✗"

        # Progress line
        print(f"[{i:4d}/{len(unique_items)}] {status}  {item['page_name'][:35]:<35}  {filename[:50]}")
        time.sleep(DELAY)

    print(f"\n{'─'*60}")
    print(f"Done.  Downloaded: {ok}  |  Skipped (exists): {skip}  |  Failed: {fail}")
    print(f"Images saved to: {OUTPUT_DIR.resolve()}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python download_ad_images.py <path_to_ads.json>")
        sys.exit(1)
    main(sys.argv[1])
