"""Opt-in same-origin weekly ranking. No per-event or user records."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date, datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
from zoneinfo import ZoneInfo


ROUTE = "/api/tavern/weekly-ranking"
CHARACTERS = frozenset({"yan", "xing", "neon", "amber"})
LOCAL_ZONE = ZoneInfo("Asia/Shanghai")
MAX_BODY = 128
RETENTION_WEEKS = 12
MAX_WEEKLY_COUNT = 10_000_000

SCHEMA = """
CREATE TABLE IF NOT EXISTS ranking_counts (
    week_start TEXT NOT NULL,
    character_id TEXT NOT NULL,
    count INTEGER NOT NULL CHECK(count >= 1 AND count <= 10000000),
    PRIMARY KEY (week_start, character_id)
) WITHOUT ROWID;
"""


def week_start(now: datetime | None = None) -> date:
    if now is not None and now.utcoffset() is None:
        raise ValueError("A timezone-aware datetime is required")
    today = (now or datetime.now(LOCAL_ZONE)).astimezone(LOCAL_ZONE).date()
    return today - timedelta(days=today.weekday())


class Store:
    def __init__(self, path: Path):
        self.path = path
        with closing(self.connect()) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(SCHEMA)

    def connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=3)

    def add(self, week: date, character: str) -> None:
        if character not in CHARACTERS:
            raise ValueError("Unknown character")
        oldest = week - timedelta(weeks=RETENTION_WEEKS - 1)
        with closing(self.connect()) as conn, conn:
            conn.execute(
                "INSERT INTO ranking_counts (week_start, character_id, count) "
                "VALUES (?, ?, 1) ON CONFLICT (week_start, character_id) "
                "DO UPDATE SET count = min(count + 1, ?)",
                (week.isoformat(), character, MAX_WEEKLY_COUNT),
            )
            conn.execute(
                "DELETE FROM ranking_counts WHERE week_start < ?",
                (oldest.isoformat(),),
            )

    def snapshot(self, week: date) -> list[dict[str, str | int]]:
        with closing(self.connect()) as conn:
            rows = conn.execute(
                "SELECT character_id, count FROM ranking_counts "
                "WHERE week_start = ? ORDER BY count DESC, character_id",
                (week.isoformat(),),
            ).fetchall()
        return [
            {"characterId": character, "count": count}
            for character, count in rows
            if character in CHARACTERS
        ]


class AddBudget:
    """Global in-memory budget: a burst of 18, refilled at 90/minute."""

    def __init__(self, burst: float = 18, refill: float = 1.5):
        self._burst = burst
        self._remaining = burst
        self._refill = refill
        self._checked = time.monotonic()
        self._lock = threading.Lock()

    def take(self) -> bool:
        with self._lock:
            now = time.monotonic()
            self._remaining = min(
                self._burst,
                self._remaining + (now - self._checked) * self._refill,
            )
            self._checked = now
            if self._remaining < 1:
                return False
            self._remaining -= 1
            return True


class RankingServer(ThreadingHTTPServer):
    def __init__(self, port: int, origin: str, store: Store | None):
        self.origin = origin
        self.store = store
        self.budget = AddBudget()
        # A reverse proxy must buffer requests before forwarding to loopback.
        super().__init__(("127.0.0.1", port), RankingHandler)

    def handle_error(self, request, client_address):
        # Do not emit client addresses, payloads, or tracebacks.
        print("Weekly ranking request terminated.", flush=True)


class RankingHandler(BaseHTTPRequestHandler):
    # Keep connections short-lived: no cross-request state stored.
    timeout = 4

    def log_message(self, *args):
        pass

    def respond(self, status: int, payload: dict) -> None:
        data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cache-Control", "no-store")
        if status == HTTPStatus.TOO_MANY_REQUESTS:
            self.send_header("Retry-After", "10")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != ROUTE:
            return self.respond(404, {"error": "not_found"})
        week = week_start()
        store = self.server.store
        try:
            rows = [] if store is None else store.snapshot(week)
        except sqlite3.Error:
            return self.respond(503, {"error": "ranking_unavailable"})
        self.respond(
            200, {"enabled": store is not None, "weekStart": week.isoformat(), "rows": rows}
        )

    def do_POST(self):
        if self.path != ROUTE:
            return self.respond(404, {"error": "not_found"})
        store = self.server.store
        if store is None:
            return self.respond(503, {"error": "ranking_disabled"})
        if self.headers.get_all("Origin") != [self.server.origin]:
            return self.respond(403, {"error": "origin_not_allowed"})
        # Fetch Metadata may be absent in an older webview; exact Origin is required.
        if self.headers.get("Sec-Fetch-Site") not in {None, "same-origin"}:
            return self.respond(403, {"error": "origin_not_allowed"})
        if self.headers.get_content_type() != "application/json":
            return self.respond(415, {"error": "json_required"})
        if "Transfer-Encoding" in self.headers:
            return self.respond(400, {"error": "invalid_length"})
        lengths = self.headers.get_all("Content-Length") or []
        if len(lengths) != 1 or re.fullmatch(r"[0-9]{1,3}", lengths[0]) is None:
            return self.respond(400, {"error": "invalid_length"})
        size = int(lengths[0])
        if size < 1 or size > MAX_BODY:
            return self.respond(413, {"error": "invalid_length"})
        try:
            raw = self.rfile.read(size)
            if len(raw) != size:
                return self.respond(400, {"error": "invalid_length"})
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError, RecursionError, TimeoutError):
            return self.respond(400, {"error": "invalid_json"})
        if not isinstance(data, dict) or data.keys() != {"characterId"}:
            return self.respond(400, {"error": "invalid_character"})
        character = data["characterId"]
        if not isinstance(character, str) or character not in CHARACTERS:
            return self.respond(400, {"error": "invalid_character"})
        if not self.server.budget.take():
            return self.respond(429, {"error": "busy"})
        try:
            store.add(week_start(), character)
        except sqlite3.Error:
            return self.respond(503, {"error": "ranking_unavailable"})
        self.respond(200, {"ok": True})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--origin", required=True, help="Exact HTTPS origin, without slash")
    parser.add_argument("--enable-ranking", action="store_true")
    parser.add_argument("--database", type=Path)
    args = parser.parse_args()
    if re.fullmatch(
        r"https://[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[0-9]{1,5})?", args.origin
    ) is None:
        parser.error("--origin must be an exact canonical lowercase HTTPS origin without a slash")
    if args.enable_ranking and args.database is None:
        parser.error("--enable-ranking requires --database")
    store = Store(args.database) if args.enable_ranking else None
    with RankingServer(args.port, args.origin, store) as server:
        print(f"Weekly ranking listener on 127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
