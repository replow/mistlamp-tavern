"""Actual loopback HTTP and SQLite smoke tests; uses only a temp database."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, closing
from datetime import UTC, date, datetime
import http.client
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from weekly_ranking import AddBudget, RankingServer, ROUTE, Store, week_start
import json


ORIGIN = "https://tavern.test"


@contextmanager
def running(store=None):
    with RankingServer(0, ORIGIN, store) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join(3)


def call(server, method="GET", payload=None, headers=None, path=ROUTE):
    with closing(http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=4)) as conn:
        conn.request(method, path, payload, headers or {})
        res = conn.getresponse()
        return res.status, dict(res.getheaders()), json.loads(res.read())


def add(server, character):
    return call(
        server, "POST", json.dumps({"characterId": character}),
        {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"},
    )


class WeeklyRankingTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "ranking.sqlite3"

    def test_exact_beijing_monday_boundary(self):
        self.assertEqual(week_start(datetime(2026, 12, 6, 15, 59, 59, tzinfo=UTC)), date(2026, 11, 30))
        self.assertEqual(week_start(datetime(2026, 12, 6, 16, 0, 0, tzinfo=UTC)), date(2026, 12, 7))

    def test_off_mode_no_db_or_recording(self):
        with running() as server:
            code, headers, payload = call(server)
            self.assertEqual(code, 200)
            self.assertEqual(payload, {"enabled": False, "weekStart": week_start().isoformat(), "rows": []})
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertNotIn("Access-Control-Allow-Origin", headers)
            self.assertEqual(add(server, "yan")[0], 503)
        self.assertFalse(self.db.exists())

    def test_posts_visible_across_independent_connections(self):
        with running(Store(self.db)) as server:
            self.assertEqual(call(server)[2]["rows"], [])
            self.assertEqual(add(server, "xing")[0], 200)
            self.assertEqual(add(server, "yan")[0], 200)
            self.assertEqual(add(server, "xing")[0], 200)
            self.assertEqual(call(server)[2]["rows"], [
                {"characterId": "xing", "count": 2},
                {"characterId": "yan", "count": 1},
            ])
        with running(Store(self.db)) as restarted:
            self.assertEqual(call(restarted)[2]["rows"][0], {"characterId": "xing", "count": 2})
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual([r[1] for r in db.execute("PRAGMA table_info(ranking_counts)")],
                             ["week_start", "character_id", "count"])

    def test_nonmember_origin_and_invalid_payload_not_counted(self):
        with running(Store(self.db)) as server:
            good = {"Origin": ORIGIN, "Content-Type": "application/json"}
            wrong_origin = {**good, "Origin": "https://different.test"}
            wrong_site = {**good, "Sec-Fetch-Site": "same-site"}
            wrong_type = {**good, "Content-Type": "text/plain"}
            cases = (
                (403, wrong_origin, '{"characterId":"yan"}'),
                (403, wrong_site, '{"characterId":"yan"}'),
                (403, {}, '{"characterId":"yan"}'),
                (415, wrong_type, '{"characterId":"yan"}'),
                (400, good, '{"characterId":"my-custom-character"}'),
                (400, good, '{"characterId":1234}'),
                (400, good, '{"characterId":["yan"]}'),
                (400, good, '{"characterId":"yan","text":"not sent"}'),
                (400, good, 'not-json'),
                (413, good, ' '*140),
            )
            for expected, headers, payload in cases:
                with self.subTest(expected=expected, headers=headers, payload=payload):
                    self.assertEqual(call(server, "POST", payload, headers)[0], expected)
            self.assertEqual(call(server, path=ROUTE+"/other")[0], 404)
            self.assertEqual(call(server)[2]["rows"], [])

    def test_burst_limiting_and_concurrent_updates(self):
        with running(Store(self.db)) as server:
            server.budget = AddBudget(8, 0)
            with ThreadPoolExecutor(max_workers=4) as pool:
                statuses = list(pool.map(lambda _: add(server, "neon")[0], range(12)))
            self.assertEqual(statuses.count(200), 8)
            self.assertEqual(statuses.count(429), 4)
            self.assertEqual(call(server)[2]["rows"], [{"characterId": "neon", "count": 8}])

    def test_week_isolated_and_retention_prunes_old_rows(self):
        store = Store(self.db)
        old, previous, current = date(2026, 8, 31), date(2026, 11, 23), date(2026, 11, 30)
        store.add(old, "amber")
        store.add(previous, "yan")
        self.assertEqual(store.snapshot(current), [])
        store.add(current, "xing")
        self.assertEqual(store.snapshot(current), [{"characterId": "xing", "count": 1}])
        self.assertEqual(store.snapshot(previous), [{"characterId": "yan", "count": 1}])
        self.assertEqual(store.snapshot(old), [])


if __name__ == "__main__":
    unittest.main()
