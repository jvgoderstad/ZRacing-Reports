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
