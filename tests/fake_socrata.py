"""A fake datos.gov.co for the tests that download.

`serve()` runs a small HTTP server on this machine. It answers like the
Socrata API that datos.gov.co uses: metadata, a row count, and pages of rows.
For the four real dataset ids, the metadata is the copy recorded from
datos.gov.co in tests/data/socrata/views, so the columns and their declared
types are the real ones; the rows are synthetic. Each test can script
failures for a given request: an HTTP error, a rate limit, a cut connection
or a slow answer.
"""

import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from colombia_medicines_catalog import download as download_module
from colombia_medicines_catalog.download import download
from colombia_medicines_catalog.source import Dataset

VIEWS = Path(__file__).parent / "data" / "socrata" / "views"
DATASET = Dataset("abcd-1234", "vigentes")
PAGE_ROWS = 5


def make_rows(count: int) -> list[dict[str, str]]:
    """Rows shaped like the CUM: a null field is left out, not sent empty."""
    rows = []
    for n in range(1, count + 1):
        row = {
            "expedientecum": str(1000 + n),
            "consecutivocum": "1",
            "producto": f"ACETAMINOFÉN {n} MG",
            "fechavencimiento": "01/01/3000",
        }
        if n % 4 == 0:
            del row["fechavencimiento"]
        rows.append(row)
    return rows


ROWS = make_rows(23)


@dataclass
class Fault:
    """What the server does instead of answering one request normally."""

    status: int = 0
    retry_after: str | None = None
    cut: bool = False
    delay: float = 0.0


@dataclass
class FakeSocrata:
    """A local stand-in for datos.gov.co that records every request."""

    url: str = ""
    rows: list[dict[str, str]] = field(default_factory=lambda: list(ROWS))
    # Rows for particular datasets, by id; the others get `rows`.
    rows_for: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    # Each metadata request takes the next version; the last one repeats.
    versions: list[int] = field(default_factory=lambda: [1794831203])
    count: int | None = None
    count_body: bytes | None = None
    page_body: bytes | None = None
    metadata_id: str | None = None
    metadata_body: bytes | None = None
    # Replaces the columns of the recorded metadata, as {fieldName, dataTypeName}.
    columns: list[dict[str, str]] | None = None
    # (kind, offset) -> faults used up one per request, in order.
    # kind is "metadata", "count" or "page"; offset is None except for pages.
    faults: dict[tuple[str, int | None], list[Fault]] = field(default_factory=dict)
    requests: list[tuple[str, int | None, dict[str, str], dict[str, str]]] = field(
        default_factory=list
    )

    def metadata_bytes(self, dataset_id: str, version: int) -> bytes:
        recorded = VIEWS / f"{dataset_id}.json"
        metadata: dict[str, object] = (
            json.loads(recorded.read_text(encoding="utf-8"))
            if recorded.is_file()
            else {"name": "CUM", "columns": []}
        )
        metadata["id"] = self.metadata_id or dataset_id
        metadata["rowsUpdatedAt"] = version
        if self.columns is not None:
            metadata["columns"] = self.columns
        return json.dumps(metadata, ensure_ascii=False).encode()

    def rows_of(self, dataset_id: str) -> list[dict[str, str]]:
        return self.rows_for.get(dataset_id, self.rows)

    def page_bytes(
        self, offset: int, limit: int = PAGE_ROWS, dataset_id: str = ""
    ) -> bytes:
        rows = self.rows_of(dataset_id)[offset : offset + limit]
        return json.dumps(rows, ensure_ascii=False).encode()

    def requested(self, kind: str) -> list[int | None]:
        return [offset for k, offset, _, _ in self.requests if k == kind]


@contextmanager
def serve() -> Iterator[FakeSocrata]:
    """Run a fake datos.gov.co on this machine for as long as the block lasts."""
    state = FakeSocrata()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parts = urlsplit(self.path)
            query = {key: values[0] for key, values in parse_qs(parts.query).items()}
            kind, dataset_id, offset = route(parts.path, query)
            state.requests.append((kind, offset, query, dict(self.headers)))

            queued = state.faults.get((kind, offset), [])
            fault = queued.pop(0) if queued else Fault()
            time.sleep(fault.delay)
            if fault.status:
                self.answer(fault.status, b'{"error": true}', fault.retry_after)
                return

            body = answer_body(kind, dataset_id, offset, query)
            if fault.cut:
                self.answer(200, body, cut=True)
            else:
                self.answer(200, body)

        def answer(
            self,
            status: int,
            body: bytes,
            retry_after: str | None = None,
            cut: bool = False,
        ) -> None:
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json;charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                if retry_after is not None:
                    self.send_header("Retry-After", retry_after)
                self.end_headers()
                # A cut connection: the server promised the whole body but
                # closes the connection halfway through it.
                self.wfile.write(body[: len(body) // 2] if cut else body)
                if cut:
                    self.close_connection = True
            except (BrokenPipeError, ConnectionResetError):
                pass  # the client gave up, as the timeout test intends

        def log_message(self, *args: object) -> None:
            pass

    def route(path: str, query: dict[str, str]) -> tuple[str, str, int | None]:
        dataset_id = path.rsplit("/", 1)[-1].removesuffix(".json")
        if path.startswith("/api/views/"):
            return "metadata", dataset_id, None
        if query.get("$select") == "count(*)":
            return "count", dataset_id, None
        return "page", dataset_id, int(query.get("$offset", "0"))

    def answer_body(
        kind: str, dataset_id: str, offset: int | None, query: dict[str, str]
    ) -> bytes:
        if kind == "metadata" and state.metadata_body is not None:
            return state.metadata_body
        if kind == "metadata":
            version = (
                state.versions.pop(0) if len(state.versions) > 1 else state.versions[0]
            )
            return state.metadata_bytes(dataset_id, version)
        if kind == "count":
            if state.count_body is not None:
                return state.count_body
            rows = state.rows_of(dataset_id)
            count = len(rows) if state.count is None else state.count
            return json.dumps([{"count": str(count)}]).encode()
        if state.page_body is not None:
            return state.page_body
        assert offset is not None
        return state.page_bytes(offset, int(query["$limit"]), dataset_id)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    # A short poll interval makes shutdown() return quickly.
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    state.url = f"http://127.0.0.1:{server.server_address[1]}"
    yield state
    server.shutdown()
    server.server_close()


@dataclass
class Run:
    sleeps: list[float] = field(default_factory=list)
    log: list[str] = field(default_factory=list)


def run(
    socrata: FakeSocrata, dest: Path, run_log: Run | None = None, **options: object
) -> download_module.DownloadReport:
    record = run_log or Run()
    settings: dict[str, object] = {
        "base_url": socrata.url,
        "page_rows": PAGE_ROWS,
        "sleep": record.sleeps.append,
        "log": record.log.append,
    }
    settings.update(options)
    return download(DATASET, dest, **settings)  # type: ignore[arg-type]


def page_files(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.glob("page-*.json"))


def all_rows(folder: Path) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for name in page_files(folder):
        rows += json.loads((folder / name).read_bytes())
    return rows
