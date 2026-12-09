"""A fake GitHub for the tests that download a published release.

`serve()` runs a small HTTP server on this machine. It answers like the
GitHub REST API: a list of releases, each with its files. A file's download
address answers with a redirect to where the file is, as GitHub does. Each
test chooses the releases to publish, and can break the list or a file.
"""

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


@dataclass
class Published:
    """A release on the fake GitHub: its tag and the files in it."""

    tag: str
    folder: Path
    draft: bool = False
    tampered: set[str] = field(default_factory=set)
    left_out: set[str] = field(default_factory=set)
    failing: set[str] = field(default_factory=set)
    cut: set[str] = field(default_factory=set)


@dataclass
class FakeGitHub:
    """What the server publishes, and every request it got."""

    url: str = ""
    releases: list[Published] = field(default_factory=list)
    list_status: int = 200
    requests: list[tuple[str, dict[str, str]]] = field(default_factory=list)

    @property
    def api_url(self) -> str:
        return f"{self.url}/repos/owner/repo/releases?per_page=100"

    def file_requests(self) -> list[str]:
        return [path for path, _ in self.requests if path.startswith("/files/")]

    def release_list(self) -> list[dict[str, Any]]:
        return [
            {
                "tag_name": release.tag,
                "draft": release.draft,
                "assets": [
                    {
                        "name": path.name,
                        "browser_download_url": (
                            f"{self.url}/download/{release.tag}/{path.name}"
                        ),
                    }
                    for path in sorted(release.folder.iterdir())
                    if path.name not in release.left_out
                ],
            }
            for release in self.releases
        ]

    def file_body(self, tag: str, name: str) -> bytes | None:
        release = next((r for r in self.releases if r.tag == tag), None)
        if release is None or not (release.folder / name).is_file():
            return None
        if name in release.failing:
            return b""
        body = (release.folder / name).read_bytes()
        return body + b"tampered" if name in release.tampered else body


@contextmanager
def serve() -> Iterator[FakeGitHub]:
    """Run a fake GitHub on this machine for as long as the block lasts."""
    state = FakeGitHub()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            state.requests.append((path, dict(self.headers)))
            parts = path.strip("/").split("/")
            if path == "/repos/owner/repo/releases":
                if state.list_status != 200:
                    self.answer(state.list_status, b'{"message": "unavailable"}')
                else:
                    self.answer(200, json.dumps(state.release_list()).encode())
            elif parts[0] == "download" and len(parts) == 3:
                # GitHub sends file downloads to another host; here, another path.
                self.send_response(302)
                self.send_header("Location", f"{state.url}/files/{parts[1]}/{parts[2]}")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif parts[0] == "files" and len(parts) == 3:
                release = next((r for r in state.releases if r.tag == parts[1]), None)
                if release is not None and parts[2] in release.cut:
                    self.close_connection = True  # no answer at all
                    return
                body = state.file_body(parts[1], parts[2])
                if body is None:
                    self.answer(404, b"not found")
                elif not body:
                    self.answer(500, b"server error")
                else:
                    self.answer(200, body)
            else:
                self.answer(404, b"not found")

        def answer(self, status: int, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            """Keep the test output free of one line per request."""

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        state.url = f"http://127.0.0.1:{server.server_address[1]}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield state
        finally:
            server.shutdown()
            thread.join()
