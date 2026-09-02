#!/usr/bin/env python3
"""Synchronise unfinished AudioBookShelf podcast episodes with a playlist."""

from __future__ import annotations

import argparse
import json
import logging
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

import requests
from requests import Response, Session
from requests.adapters import HTTPAdapter
from requests.exceptions import RequestException
from urllib3.util.retry import Retry

DEFAULT_TIMEOUT = 30
DEFAULT_PAGE_SIZE = 100
DEFAULT_RETRIES = 3
DEFAULT_BACKOFF_FACTOR = 0.5
DEFAULT_LOG_MAX_BYTES = 5 * 1024 * 1024
DEFAULT_LOG_BACKUP_COUNT = 3
LOG_FORMAT = "%(asctime)s [%(levelname)s] %(message)s"
log = logging.getLogger("absqueue")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sync unfinished podcast episodes to an AudioBookShelf playlist")
    parser.add_argument("--config", required=True, help="Path to JSON config file")
    parser.add_argument("--remove-finished", action="store_true", help="Remove finished episodes from the playlist")
    parser.add_argument("--dry-run", action="store_true", help="Show changes without modifying the playlist")
    return parser.parse_args()


def load_config(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ValueError(f"Config file not found: {path}")
    try:
        with path.open("r", encoding="utf-8") as config_file:
            config = json.load(config_file)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read config file {path}: {exc}") from exc
    if not isinstance(config, dict):
        raise ValueError("Config root must be a JSON object")
    base_url, token = config.get("base_url"), config.get("token")
    if not isinstance(base_url, str) or not base_url.strip():
        raise ValueError("'base_url' must be a non-empty string")
    if not isinstance(token, str) or not token.strip():
        raise ValueError("'token' must be a non-empty string")
    numeric_options = {
        "timeout": (DEFAULT_TIMEOUT, 0, False),
        "page_size": (DEFAULT_PAGE_SIZE, 0, True),
        "retries": (DEFAULT_RETRIES, -1, True),
        "backoff_factor": (DEFAULT_BACKOFF_FACTOR, -1, False),
        "requests_per_second": (0, -1, False),
        "log_max_bytes": (DEFAULT_LOG_MAX_BYTES, 0, True),
        "log_backup_count": (DEFAULT_LOG_BACKUP_COUNT, -1, True),
    }
    for name, (default, lower_bound, integer_only) in numeric_options.items():
        value = config.get(name, default)
        expected = int if integer_only else (int, float)
        if isinstance(value, bool) or not isinstance(value, expected) or value <= lower_bound:
            qualifier = "positive" if lower_bound == 0 else "non-negative"
            kind = "integer" if integer_only else "number"
            raise ValueError(f"'{name}' must be a {qualifier} {kind}")
        config[name] = int(value) if integer_only else float(value)
    log_file = config.get("log_file", "podcast_sync.log")
    if not isinstance(log_file, str) or not log_file.strip():
        raise ValueError("'log_file' must be a non-empty string")
    config["log_file"] = log_file
    config["base_url"] = base_url.rstrip("/")
    return config


def setup_logging(config_path: Path, config: dict[str, Any]) -> None:
    log_path = Path(config["log_file"])
    if not log_path.is_absolute():
        log_path = config_path.parent / log_path
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handlers: list[logging.Handler] = [
            RotatingFileHandler(
                log_path,
                maxBytes=config["log_max_bytes"],
                backupCount=config["log_backup_count"],
                encoding="utf-8",
            ),
            logging.StreamHandler(),
        ]
    except OSError as exc:
        handlers = [logging.StreamHandler()]
        logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, handlers=handlers)
        log.warning("Could not open log file %s: %s", log_path, exc)
        return
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, handlers=handlers)


class RateLimitedSession(requests.Session):
    """Session that optionally spaces requests to protect the server."""

    def __init__(self, requests_per_second: float = 0) -> None:
        super().__init__()
        self.minimum_interval = 1 / requests_per_second if requests_per_second else 0
        self._last_request_started: float | None = None

    def request(self, method: str, url: str, **kwargs: Any) -> Response:  # type: ignore[override]
        if self.minimum_interval and self._last_request_started is not None:
            remaining = self.minimum_interval - (time.monotonic() - self._last_request_started)
            if remaining > 0:
                time.sleep(remaining)
        self._last_request_started = time.monotonic()
        return super().request(method, url, **kwargs)


def create_session(config: dict[str, Any]) -> Session:
    session = RateLimitedSession(config["requests_per_second"])
    retry = Retry(
        total=config["retries"],
        connect=config["retries"],
        read=config["retries"],
        status=config["retries"],
        backoff_factor=config["backoff_factor"],
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET", "HEAD", "OPTIONS"}),
        respect_retry_after_header=True,
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    session.headers.update(
        {
            "Authorization": f"Bearer {config['token']}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
    )
    return session


def response_json(response: Response, context: str) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError(f"{context}: API returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"{context}: API returned an unexpected JSON shape")
    return data


def request_json(session: Session, method: str, url: str, timeout: float, context: str, **kwargs: Any) -> tuple[Response, dict[str, Any]]:
    try:
        response = session.request(method, url, timeout=timeout, **kwargs)
        response.raise_for_status()
    except RequestException as exc:
        raise RuntimeError(f"{context}: request failed: {exc}") from exc
    return response, response_json(response, context)


def fetch_library_items(
    session: Session,
    url: str,
    timeout: float,
    page_size: int,
) -> list[dict[str, Any]]:
    """Fetch every zero-indexed page from a library items endpoint."""
    collected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    page = 0
    while True:
        _, data = request_json(
            session,
            "GET",
            url,
            timeout,
            f"Fetching podcast items page {page}",
            params={"limit": page_size, "page": page},
        )
        results = data.get("results")
        if not isinstance(results, list):
            raise RuntimeError(f"Fetching podcast items page {page}: 'results' is not a list")
        valid_results = [item for item in results if isinstance(item, dict)]
        new_results: list[dict[str, Any]] = []
        new_ids: set[str] = set()
        for item in valid_results:
            item_id = item.get("id")
            if isinstance(item_id, str):
                if item_id in seen_ids or item_id in new_ids:
                    continue
                new_ids.add(item_id)
            new_results.append(item)
        if page > 0 and results and not new_ids:
            raise RuntimeError("Pagination returned a repeated page; aborting to avoid an infinite loop")
        seen_ids.update(new_ids)
        collected.extend(new_results)

        total = data.get("total")
        if isinstance(total, int) and not isinstance(total, bool) and len(collected) >= total:
            break
        if len(results) < page_size:
            break
        page += 1
    return collected


def parse_pubdate(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = parsedate_to_datetime(value)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def named_entry(entries: Any, name: str) -> dict[str, Any] | None:
    if not isinstance(entries, list):
        return None
    wanted = name.casefold()
    for entry in entries:
        if isinstance(entry, dict) and isinstance(entry.get("name"), str) and entry["name"].casefold() == wanted:
            return entry
    return None


def playlist_items(playlist: dict[str, Any]) -> list[dict[str, Any]]:
    items = playlist.get("items", [])
    if not isinstance(items, list):
        log.warning("Playlist has malformed items; treating it as empty")
        return []
    return [item for item in items if isinstance(item, dict)]


def run(
    config: dict[str, Any],
    remove_finished: bool,
    dry_run: bool = False,
    session: Session | None = None,
) -> None:
    base_url, timeout = config["base_url"], config["timeout"]
    library_name, playlist_name = config.get("library_name", "Podcasts"), config.get("playlist_name", "Podcast")
    auto_add = config.get("auto_add", False)
    if not isinstance(library_name, str) or not library_name.strip():
        raise ValueError("'library_name' must be a non-empty string")
    if not isinstance(playlist_name, str) or not playlist_name.strip():
        raise ValueError("'playlist_name' must be a non-empty string")
    if not isinstance(auto_add, bool):
        raise ValueError("'auto_add' must be true or false")

    session = session or create_session(config)
    if dry_run:
        log.info("Dry-run enabled: no playlist changes will be sent")
    _, libraries_data = request_json(session, "GET", f"{base_url}/api/libraries", timeout, "Fetching libraries")
    library = named_entry(libraries_data.get("libraries"), library_name)
    library_id = library.get("id") if library else None
    if not isinstance(library_id, str) or not library_id:
        raise RuntimeError(f"Library '{library_name}' not found or has no ID")
    log.info("Using library '%s' with ID: %s", library_name, library_id)

    podcasts = fetch_library_items(
        session,
        f"{base_url}/api/libraries/{library_id}/items",
        timeout,
        config["page_size"],
    )
    _, playlists_data = request_json(
        session,
        "GET",
        f"{base_url}/api/libraries/{library_id}/playlists",
        timeout,
        f"Fetching playlists for library {library_id}",
    )
    playlist = named_entry(playlists_data.get("playlists"), playlist_name)
    playlist_exists = playlist is not None
    if playlist is None:
        if not auto_add:
            log.info("Playlist '%s' not found; auto-add is disabled, so it will not be created", playlist_name)
            playlist = {"id": "not-created", "name": playlist_name, "items": []}
        elif dry_run:
            log.info("Would create playlist '%s'", playlist_name)
            playlist = {"id": "dry-run", "name": playlist_name, "items": []}
        else:
            log.info("Playlist '%s' not found; creating it", playlist_name)
            _, playlist = request_json(session, "POST", f"{base_url}/api/playlists", timeout, "Creating playlist", json={"libraryId": library_id, "name": playlist_name})
    playlist_id = playlist.get("id")
    if not isinstance(playlist_id, str) or not playlist_id:
        raise RuntimeError("Playlist has no valid ID")
    existing_episode_ids = {item.get("episodeId") for item in playlist_items(playlist) if isinstance(item.get("episodeId"), str)}
    new_episodes: list[tuple[datetime | None, str, str, str, str]] = []
    error_count = 0
    log.info("Analyzing %d podcast items", len(podcasts))

    for podcast in podcasts:
        if not isinstance(podcast, dict) or not isinstance(podcast.get("id"), str):
            log.warning("Skipping malformed podcast entry")
            continue
        item_id = podcast["id"]
        media, metadata = podcast.get("media"), None
        if isinstance(media, dict) and isinstance(media.get("metadata"), dict):
            metadata = media["metadata"]
        podcast_title = metadata.get("title", "Untitled Podcast") if metadata else "Untitled Podcast"
        try:
            _, item_data = request_json(session, "GET", f"{base_url}/api/items/{item_id}?expanded=1&include=progress", timeout, f"Fetching podcast {item_id}")
            item_media = item_data.get("media")
            episodes = item_media.get("episodes", []) if isinstance(item_media, dict) else []
            if not isinstance(episodes, list):
                log.warning("Skipping podcast '%s': episodes is not a list", podcast_title)
                continue
            for episode in episodes:
                if not isinstance(episode, dict) or not isinstance(episode.get("id"), str):
                    log.warning("Skipping malformed episode in '%s'", podcast_title)
                    continue
                episode_id = episode["id"]
                if episode_id in existing_episode_ids:
                    continue
                try:
                    progress_response = session.get(f"{base_url}/api/me/progress/{item_id}/{episode_id}", timeout=timeout)
                    if progress_response.status_code == 404:
                        unfinished = True
                    elif progress_response.status_code == 200:
                        progress_data = response_json(progress_response, f"Reading progress for {episode_id}")
                        unfinished = not progress_data.get("isFinished", False)
                    else:
                        log.warning("Skipping episode %s: progress request returned HTTP %s", episode_id, progress_response.status_code)
                        error_count += 1
                        continue
                except (RequestException, RuntimeError) as exc:
                    log.warning("Skipping episode %s: progress request failed: %s", episode_id, exc)
                    error_count += 1
                    continue
                if unfinished:
                    new_episodes.append((parse_pubdate(episode.get("pubDate")), str(podcast_title), str(episode.get("title", "Untitled")), episode_id, item_id))
        except RuntimeError as exc:
            log.error("Could not process podcast '%s': %s", podcast_title, exc)
            error_count += 1

    new_episodes.sort(key=lambda episode: episode[0] or datetime.min.replace(tzinfo=timezone.utc))
    log.info("Found %d new episodes for playlist '%s'", len(new_episodes), playlist_name)
    for _, podcast_title, episode_title, episode_id, item_id in new_episodes:
        log.info("- %s – %s (ID: %s)", podcast_title, episode_title, episode_id)
        if not auto_add:
            continue
        if dry_run:
            log.info("  Would add to playlist")
            continue
        try:
            response = session.post(f"{base_url}/api/playlists/{playlist_id}/item", json={"libraryItemId": item_id, "episodeId": episode_id}, timeout=timeout)
            response.raise_for_status()
            existing_episode_ids.add(episode_id)
            log.info("  Added to playlist")
        except RequestException as exc:
            log.warning("  Could not add episode %s: %s", episode_id, exc)
            error_count += 1
    if remove_finished and playlist_exists:
        error_count += remove_finished_episodes(session, base_url, playlist_id, timeout, dry_run)
    elif remove_finished:
        log.info("No existing playlist to inspect for finished episodes")
    if error_count:
        raise RuntimeError(f"Sync completed with {error_count} error(s); see the log for details")


def remove_finished_episodes(
    session: Session,
    base_url: str,
    playlist_id: str,
    timeout: float,
    dry_run: bool = False,
) -> int:
    error_count = 0
    _, playlist = request_json(session, "GET", f"{base_url}/api/playlists/{playlist_id}", timeout, "Fetching current playlist")
    for item in playlist_items(playlist):
        episode_id, item_id = item.get("episodeId"), item.get("libraryItemId")
        if not isinstance(episode_id, str) or not isinstance(item_id, str):
            log.warning("Skipping malformed playlist item")
            continue
        try:
            progress = session.get(f"{base_url}/api/me/progress/{item_id}/{episode_id}", timeout=timeout)
            if progress.status_code == 404:
                continue
            if progress.status_code != 200:
                log.warning("Could not check episode %s: progress request returned HTTP %s", episode_id, progress.status_code)
                error_count += 1
                continue
            if not response_json(progress, f"Reading progress for {episode_id}").get("isFinished", False):
                continue
            if dry_run:
                log.info("Would remove finished episode %s", episode_id)
                continue
            response = session.delete(f"{base_url}/api/playlists/{playlist_id}/item/{item_id}/{episode_id}", timeout=timeout)
            response.raise_for_status()
            log.info("Removed finished episode %s", episode_id)
        except (RequestException, RuntimeError) as exc:
            log.warning("Could not remove episode %s: %s", episode_id, exc)
            error_count += 1
    return error_count


def main() -> int:
    args = parse_args()
    config_path = Path(args.config).expanduser()
    try:
        config = load_config(config_path)
        setup_logging(config_path, config)
        run(config, args.remove_finished, args.dry_run)
        log.info("Sync complete")
        return 0
    except (ValueError, RuntimeError) as exc:
        log.error("Sync failed: %s", exc)
        return 1
    except KeyboardInterrupt:
        log.warning("Interrupted by user")
        return 130
    except Exception:
        log.exception("Sync failed due to an unexpected error")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
