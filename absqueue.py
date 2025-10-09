import argparse
import json
import logging
import requests
from email.utils import parsedate_to_datetime
from pathlib import Path
from datetime import datetime

# === Argument parsing ===
parser = argparse.ArgumentParser(description="Sync unfinished podcast episodes to a playlist in Audiobookshelf")
parser.add_argument("--config", required=True, help="Path to JSON config file")
parser.add_argument("--remove-finished", action="store_true", help="Remove finished episodes from the playlist")
args = parser.parse_args()

# === Load config from JSON file ===
config_path = Path(args.config)
if not config_path.exists():
    raise FileNotFoundError(f"❌ Config file not found: {config_path}")

with open(config_path, "r", encoding="utf-8") as f:
    config = json.load(f)

BASE_URL = config.get("base_url", "").rstrip("/")
AUTH_TOKEN = config.get("token")
TARGET_LIBRARY_NAME = config.get("library_name", "Podcasts")
PLAYLIST_NAME = config.get("playlist_name", "Podcast")
auto_add = config.get("auto_add", False)

# === Logging: Save log file next to config file ===
config_path = Path(args.config)
if not config_path.exists():
    raise FileNotFoundError(f"❌ Config file not found: {config_path}")

log_dir = config_path.parent
log_file = log_dir / "podcast_sync.log"  # Optional: log_file = log_dir / f"{config_path.stem}.log"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(log_file, encoding="utf-8"),
        logging.StreamHandler()
    ]
)

log = logging.getLogger(__name__)

if not BASE_URL or not AUTH_TOKEN:
    log.error("Missing required config: 'base_url' and 'token'")
    raise ValueError("❌ 'base_url' and 'token' must be provided in the config file.")

HEADERS = {
    "Authorization": f"Bearer {AUTH_TOKEN}",
    "Content-Type": "application/json"
}

# === Step 0: Get library ID by name ===
res = requests.get(f"{BASE_URL}/api/libraries", headers=HEADERS)
res.raise_for_status()
libraries = res.json()["libraries"]

library = next((lib for lib in libraries if lib["name"].lower() == TARGET_LIBRARY_NAME.lower()), None)

if not library:
    log.error(f"Library '{TARGET_LIBRARY_NAME}' not found.")
    raise Exception(f"❌ Library '{TARGET_LIBRARY_NAME}' not found!")

LIBRARY_ID = library["id"]
log.info(f"Using library '{TARGET_LIBRARY_NAME}' with ID: {LIBRARY_ID}")

# === Step 1: Fetch podcast items ===
res = requests.get(f"{BASE_URL}/api/libraries/{LIBRARY_ID}/items", headers=HEADERS)
res.raise_for_status()
podcasts = res.json()["results"]

# === Step 2: Find or create playlist ===
res = requests.get(f"{BASE_URL}/api/playlists", headers=HEADERS)
res.raise_for_status()
playlists = res.json()["playlists"]

playlist = next((p for p in playlists if p["name"].lower() == PLAYLIST_NAME.lower()), None)

if not playlist:
    log.info(f"Playlist '{PLAYLIST_NAME}' not found – creating it …")
    create_payload = {
        "libraryId": LIBRARY_ID,
        "name": PLAYLIST_NAME
    }
    res = requests.post(f"{BASE_URL}/api/playlists", headers=HEADERS, json=create_payload)
    res.raise_for_status()
    playlist = res.json()
    log.info(f"Playlist created with ID: {playlist['id']}")

playlist_id = playlist["id"]
existing_episode_ids = set(item["episodeId"] for item in playlist.get("items", []))

# === Step 3: Collect new, unfinished episodes ===
new_episodes = []

for podcast in podcasts:
    item_id = podcast["id"]
    podcast_title = podcast["media"]["metadata"]["title"]

    try:
        url = f"{BASE_URL}/api/items/{item_id}?expanded=1&include=progress"
        response = requests.get(url, headers=HEADERS)
        response.raise_for_status()
        episodes = response.json().get("media", {}).get("episodes", [])

        for ep in episodes:
            ep_id = ep.get("id")
            ep_title = ep.get("title", "Untitled")
            pubdate_str = ep.get("pubDate")

            try:
                pubdate = parsedate_to_datetime(pubdate_str) if pubdate_str else None
            except:
                pubdate = None

            progress_url = f"{BASE_URL}/api/me/progress/{item_id}/{ep_id}"
            progress_res = requests.get(progress_url, headers=HEADERS)

            is_unfinished = (
                progress_res.status_code == 404 or
                (progress_res.status_code == 200 and not progress_res.json().get("isFinished", False))
            )

            if is_unfinished and ep_id not in existing_episode_ids:
                new_episodes.append((pubdate, podcast_title, ep_title, ep_id, item_id))

    except Exception as e:
        log.error(f"Error while processing podcast '{podcast_title}': {e}")

# === Step 4: Sort and output ===
new_episodes_sorted = sorted(
    new_episodes,
    key=lambda x: x[0] or parsedate_to_datetime("Wed, 01 Jan 1900 00:00:00 +0000")
)

log.info(f"\n📜 New episodes for playlist '{PLAYLIST_NAME}':\n")

for pubdate, podcast_title, ep_title, ep_id, item_id in new_episodes_sorted:
    date_str = pubdate.strftime("%Y-%m-%d %H:%M") if pubdate else "Unknown"
    log.info(f"- {date_str} | {podcast_title} – {ep_title} (ID: {ep_id})")

    if auto_add:
        payload = {
            "libraryItemId": item_id,
            "episodeId": ep_id
        }
        res = requests.post(
            f"{BASE_URL}/api/playlists/{playlist_id}/item",
            headers=HEADERS,
            json=payload
        )
        if res.status_code == 200:
            log.info(f"  ✅ Added to playlist")
        else:
            log.warning(f"  ❌ Failed to add: {res.status_code} – {res.text}")

# === Step 5: Remove finished episodes from playlist (if requested) ===
if args.remove_finished:
    log.info(f"\n🧹 Checking for finished episodes to remove from playlist '{PLAYLIST_NAME}':")
    
    # Get current playlist items
    res = requests.get(f"{BASE_URL}/api/playlists/{playlist_id}", headers=HEADERS)
    res.raise_for_status()
    current_playlist = res.json()
    
    episodes_to_remove = []
    
    for item in current_playlist.get("items", []):
        episode_id = item["episodeId"]
        library_item_id = item["libraryItemId"]
        
        # Check progress for this episode
        progress_url = f"{BASE_URL}/api/me/progress/{library_item_id}/{episode_id}"
        progress_res = requests.get(progress_url, headers=HEADERS)
        
        if progress_res.status_code == 200:
            progress_data = progress_res.json()
            is_finished = progress_data.get("isFinished", False)
            
            if is_finished:
                # Get episode details for logging
                try:
                    item_res = requests.get(f"{BASE_URL}/api/items/{library_item_id}?expanded=1", headers=HEADERS)
                    item_res.raise_for_status()
                    item_data = item_res.json()
                    
                    podcast_title = item_data["media"]["metadata"]["title"]
                    episode = next((ep for ep in item_data["media"]["episodes"] if ep["id"] == episode_id), None)
                    episode_title = episode["title"] if episode else "Unknown Episode"
                    
                    episodes_to_remove.append({
                        "libraryItemId": library_item_id,
                        "episodeId": episode_id,
                        "podcast_title": podcast_title,
                        "episode_title": episode_title
                    })
                    
                except Exception as e:
                    log.warning(f"Could not get details for episode {episode_id}: {e}")
                    episodes_to_remove.append({
                        "libraryItemId": library_item_id,
                        "episodeId": episode_id,
                        "podcast_title": "Unknown Podcast",
                        "episode_title": "Unknown Episode"
                    })
    
    if episodes_to_remove:
        log.info(f"Found {len(episodes_to_remove)} finished episodes to remove:")
        
        for episode in episodes_to_remove:
            log.info(f"- {episode['podcast_title']} – {episode['episode_title']} (ID: {episode['episodeId']})")
            
            # Remove episode from playlist
            remove_url = f"{BASE_URL}/api/playlists/{playlist_id}/item/{episode['libraryItemId']}/{episode['episodeId']}"
            remove_res = requests.delete(remove_url, headers=HEADERS)
            
            if remove_res.status_code == 200:
                log.info(f"  ✅ Removed from playlist")
            else:
                log.warning(f"  ❌ Failed to remove: {remove_res.status_code} – {remove_res.text}")
    else:
        log.info("No finished episodes found in playlist.")

log.info(f"\n✨ Sync complete!")
