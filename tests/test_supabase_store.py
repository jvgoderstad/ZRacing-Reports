"""The Supabase store's queries, against a recording fake of the client."""

from __future__ import annotations

from types import SimpleNamespace

from zracing.storage.supabase_store import SupabaseStore


class FakeQuery:
    def __init__(self, client, table):
        self.client = client
        self.calls = [("table", table)]

    def __getattr__(self, name):
        def record(*args, **kwargs):
            self.calls.append((name, *args))
            return self

        return record

    def execute(self):
        self.client.queries.append(self.calls)
        return SimpleNamespace(data=self.client.responses.pop(0) if self.client.responses else [])


class FakeClient:
    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.queries: list[list[tuple]] = []

    def table(self, name):
        return FakeQuery(self, name)


def test_get_result_filters_the_parent_rows_not_just_the_embed():
    """Without `!inner`, every result of the member comes back and `limit(1)`
    picks one at random — which made carded races look new and card twice."""
    client = FakeClient(responses=[[{"id": 7, "zwift_id": 1001, "discord_id": 1}], []])
    store = SupabaseStore(client)

    assert store.get_result("4488123", 1001) is None

    select = next(call for call in client.queries[-1] if call[0] == "select")
    assert "races!inner(*)" in select[1]
    assert ("eq", "races.zwift_event_id", "4488123") in client.queries[-1]


def test_state_round_trips_through_poller_state():
    client = FakeClient(responses=[[], [{"value": {"dead_cycles": 1}}]])
    store = SupabaseStore(client)

    store.set_state("watchdog", {"dead_cycles": 1})
    upsert = next(call for call in client.queries[0] if call[0] == "upsert")
    assert upsert[1]["key"] == "watchdog" and upsert[1]["value"] == {"dead_cycles": 1}

    assert store.get_state("watchdog") == {"dead_cycles": 1}


def test_missing_state_reads_as_empty():
    assert SupabaseStore(FakeClient(responses=[[]])).get_state("watchdog") == {}


def test_all_results_reads_every_page(monkeypatch):
    """Supabase caps a request at 1,000 rows; a full history is more than that."""
    client = FakeClient(responses=[[{"id": 3}, {"id": 2}], [{"id": 1}]])
    store = SupabaseStore(client)
    store.PAGE = 2
    monkeypatch.setattr(store, "_stored", lambda row: row["id"])

    assert store.all_results() == [3, 2, 1]
    ranges = [next(c for c in q if c[0] == "range") for q in client.queries]
    assert ranges == [("range", 0, 1), ("range", 2, 3)]


def test_results_since_filters_on_the_race_start_in_the_database():
    from datetime import UTC, datetime

    client = FakeClient(responses=[[]])
    store = SupabaseStore(client)
    assert store.results_since(datetime(2026, 7, 1, tzinfo=UTC)) == []
    query = client.queries[0]
    assert next(c for c in query if c[0] == "select")[1].startswith("*, races!inner(*)")
    assert ("gte", "races.started_at", "2026-07-01T00:00:00+00:00") in query
