from __future__ import annotations

import unittest
from collections.abc import Callable
from typing import Any, cast
from unittest.mock import patch

import requests
from requests.adapters import HTTPAdapter

import absqueue


class FakeResponse:
    def __init__(self, status_code: int = 200, data: Any = None) -> None:
        self.status_code = status_code
        self._data = data

    def json(self) -> Any:
        return self._data

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)  # type: ignore[arg-type]


class FakeSession:
    def __init__(self, handler: Callable[..., FakeResponse]) -> None:
        self.handler = handler
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        method = method.upper()
        self.calls.append((method, url, kwargs))
        return self.handler(method, url, **kwargs)

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> FakeResponse:
        return self.request("POST", url, **kwargs)

    def delete(self, url: str, **kwargs: Any) -> FakeResponse:
        return self.request("DELETE", url, **kwargs)


def config(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "base_url": "https://abs.example",
        "token": "secret",
        "timeout": 5.0,
        "page_size": 1,
        "retries": 3,
        "backoff_factor": 0.1,
        "requests_per_second": 0.0,
        "log_max_bytes": 1024,
        "log_backup_count": 2,
        "library_name": "Podcasts",
        "playlist_name": "Queue",
        "auto_add": True,
    }
    values.update(overrides)
    return values


class AbsQueueTests(unittest.TestCase):
    def test_fetch_library_items_reads_all_pages(self) -> None:
        def handler(method: str, url: str, **kwargs: Any) -> FakeResponse:
            page = kwargs["params"]["page"]
            return FakeResponse(data={"results": [{"id": f"pod-{page}"}], "total": 2})

        session = FakeSession(handler)
        items = absqueue.fetch_library_items(session, "https://abs.example/items", 5, 1)  # type: ignore[arg-type]

        self.assertEqual([item["id"] for item in items], ["pod-0", "pod-1"])
        self.assertEqual([call[2]["params"]["page"] for call in session.calls], [0, 1])

    def test_fetch_library_items_deduplicates_overlapping_pages(self) -> None:
        pages = {
            0: [{"id": "pod-a"}, {"id": "pod-b"}],
            1: [{"id": "pod-b"}, {"id": "pod-c"}],
            2: [{"id": "pod-c"}, {"id": "pod-d"}],
        }

        def handler(method: str, url: str, **kwargs: Any) -> FakeResponse:
            return FakeResponse(data={"results": pages[kwargs["params"]["page"]], "total": 4})

        session = FakeSession(handler)
        items = absqueue.fetch_library_items(session, "https://abs.example/items", 5, 2)  # type: ignore[arg-type]

        self.assertEqual([item["id"] for item in items], ["pod-a", "pod-b", "pod-c", "pod-d"])

    def test_dry_run_never_mutates_playlist(self) -> None:
        def handler(method: str, url: str, **kwargs: Any) -> FakeResponse:
            self.assertEqual(method, "GET", f"unexpected mutation: {method} {url}")
            if url.endswith("/api/libraries"):
                return FakeResponse(data={"libraries": [{"id": "lib", "name": "Podcasts"}]})
            if url.endswith("/api/libraries/lib/items"):
                page = kwargs["params"]["page"]
                results = [{"id": "pod", "media": {"metadata": {"title": "Show"}}}] if page == 0 else []
                return FakeResponse(data={"results": results, "total": 1})
            if url.endswith("/api/libraries/lib/playlists"):
                return FakeResponse(data={"playlists": [{"id": "pl", "name": "Queue", "items": []}]})
            if "/api/items/pod" in url:
                return FakeResponse(data={"media": {"episodes": [{"id": "new", "title": "New"}]}})
            if url.endswith("/api/me/progress/pod/new"):
                return FakeResponse(status_code=404)
            if url.endswith("/api/playlists/pl"):
                return FakeResponse(data={"items": [{"libraryItemId": "pod", "episodeId": "old"}]})
            if url.endswith("/api/me/progress/pod/old"):
                return FakeResponse(data={"isFinished": True})
            raise AssertionError(f"unexpected request: {method} {url}")

        session = FakeSession(handler)
        absqueue.run(config(), remove_finished=True, dry_run=True, session=session)  # type: ignore[arg-type]
        self.assertFalse(any(method in {"POST", "DELETE"} for method, _, _ in session.calls))

    def test_normal_run_adds_and_removes_episodes(self) -> None:
        def handler(method: str, url: str, **kwargs: Any) -> FakeResponse:
            if url.endswith("/api/libraries"):
                return FakeResponse(data={"libraries": [{"id": "lib", "name": "Podcasts"}]})
            if url.endswith("/api/libraries/lib/items"):
                return FakeResponse(data={"results": [{"id": "pod"}], "total": 1})
            if url.endswith("/api/libraries/lib/playlists"):
                return FakeResponse(data={"playlists": [{"id": "pl", "name": "Queue", "items": []}]})
            if "/api/items/pod" in url:
                return FakeResponse(data={"media": {"episodes": [{"id": "new"}]}})
            if url.endswith("/api/me/progress/pod/new"):
                return FakeResponse(status_code=404)
            if method == "POST" and url.endswith("/api/playlists/pl/item"):
                return FakeResponse(data={})
            if method == "GET" and url.endswith("/api/playlists/pl"):
                return FakeResponse(data={"items": [{"libraryItemId": "pod", "episodeId": "old"}]})
            if url.endswith("/api/me/progress/pod/old"):
                return FakeResponse(data={"isFinished": True})
            if method == "DELETE" and url.endswith("/api/playlists/pl/item/pod/old"):
                return FakeResponse(data={})
            raise AssertionError(f"unexpected request: {method} {url}")

        session = FakeSession(handler)
        absqueue.run(config(), remove_finished=True, session=session)  # type: ignore[arg-type]
        methods = [method for method, _, _ in session.calls]
        self.assertIn("POST", methods)
        self.assertIn("DELETE", methods)

    def test_auto_add_disabled_does_not_create_missing_playlist(self) -> None:
        def handler(method: str, url: str, **kwargs: Any) -> FakeResponse:
            self.assertEqual(method, "GET", f"unexpected mutation: {method} {url}")
            if url.endswith("/api/libraries"):
                return FakeResponse(data={"libraries": [{"id": "lib", "name": "Podcasts"}]})
            if url.endswith("/api/libraries/lib/items"):
                return FakeResponse(data={"results": [], "total": 0})
            if url.endswith("/api/libraries/lib/playlists"):
                return FakeResponse(data={"playlists": []})
            raise AssertionError(f"unexpected request: {method} {url}")

        session = FakeSession(handler)
        absqueue.run(config(auto_add=False), remove_finished=False, session=session)  # type: ignore[arg-type]

        self.assertFalse(any(method in {"POST", "DELETE"} for method, _, _ in session.calls))

    def test_progress_failure_is_reported_after_scan(self) -> None:
        def handler(method: str, url: str, **kwargs: Any) -> FakeResponse:
            if url.endswith("/api/libraries"):
                return FakeResponse(data={"libraries": [{"id": "lib", "name": "Podcasts"}]})
            if url.endswith("/api/libraries/lib/items"):
                return FakeResponse(data={"results": [{"id": "pod"}], "total": 1})
            if url.endswith("/api/libraries/lib/playlists"):
                return FakeResponse(data={"playlists": [{"id": "pl", "name": "Queue", "items": []}]})
            if "/api/items/pod" in url:
                return FakeResponse(data={"media": {"episodes": [{"id": "episode"}]}})
            if url.endswith("/api/me/progress/pod/episode"):
                return FakeResponse(status_code=500)
            raise AssertionError(f"unexpected request: {method} {url}")

        session = FakeSession(handler)
        with self.assertRaisesRegex(RuntimeError, r"Sync completed with 1 error"):
            absqueue.run(config(), remove_finished=False, session=session)  # type: ignore[arg-type]

    def test_retry_configuration_and_rate_limit(self) -> None:
        session = absqueue.create_session(config(retries=4, backoff_factor=0.25))
        retry = cast(HTTPAdapter, session.get_adapter("https://")).max_retries
        self.assertEqual(retry.total, 4)
        self.assertEqual(retry.backoff_factor, 0.25)
        assert retry.allowed_methods is not None
        self.assertNotIn("POST", retry.allowed_methods)

        limited = absqueue.RateLimitedSession(2)
        with (
            patch("absqueue.time.monotonic", side_effect=[0.0, 0.2, 0.5]),
            patch("absqueue.time.sleep") as sleep,
            patch.object(requests.Session, "request", return_value=FakeResponse()),
        ):
            limited.get("https://abs.example/one")
            limited.get("https://abs.example/two")
        sleep.assert_called_once_with(0.3)


if __name__ == "__main__":
    unittest.main()
