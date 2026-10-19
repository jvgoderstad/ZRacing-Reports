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


def test_the_field_is_upserted_in_one_request_and_read_back():
    from zracing.models import FieldPower

    client = FakeClient(responses=[[], [{"race_id": "9", "zwift_id": 7, "weight_kg": "70",
                                        "started_at": "2026-10-01T10:00:00+00:00",
                                        "peak_20m": 250}]])
    store = SupabaseStore(client)
    store.save_field([FieldPower("9", 7, None, 70.0, peak_20m=250),
                      FieldPower("9", 8, None, 80.0, peak_20m=260)])
    upsert = next(call for call in client.queries[0] if call[0] == "upsert")
    assert [row["zwift_id"] for row in upsert[1]] == [7, 8]
    assert ("table", "field_powers") in client.queries[0]
    store.save_field([])  # nothing to send, no request
    assert len(client.queries) == 1

    from datetime import UTC, datetime

    rows = store.field_since(datetime(2026, 9, 1, tzinfo=UTC))
    assert rows[0].weight_kg == 70.0 and rows[0].peak_20m == 250 and rows[0].peak_5s is None


def test_races_without_a_route_or_type_are_found_and_filled_in():
    client = FakeClient(responses=[[
        {"zwift_event_id": "5", "route": None, "race_type": None},
        {"zwift_event_id": "6", "route": "Croissant, France", "race_type": None},
    ], []])
    store = SupabaseStore(client)
    assert store.races_missing_meta() == {"5": (True, True), "6": (False, True)}
    assert ("or_", "route.is.null,race_type.is.null") in client.queries[0]
    store.set_race_meta("5", "Croissant, France", 22.0, "")
    update = next(call for call in client.queries[1] if call[0] == "update")
    assert update[1] == {"route": "Croissant, France", "distance_km": 22.0, "race_type": ""}
    assert ("eq", "zwift_event_id", "5") in client.queries[1]
    store.set_race_meta("6", None, None, None)  # nothing to send
    assert len(client.queries) == 2


def test_segment_times_and_names_round_trip():
    from zracing.models import Segment, SegmentEffort

    client = FakeClient(responses=[[], [{"race_id": "5", "zwift_id": 1, "segment_id": 38,
                                         "seconds": "255.17", "watts": 346, "wkg": "4.9",
                                         "started_at": None, "event_title": "ZRL"}],
                                   [], [{"id": 38, "name": "Titans Grove Forward",
                                         "kind": "KOM"}]])
    store = SupabaseStore(client)
    store.save_efforts([SegmentEffort("5", 1, 38, 255.17)])
    assert ("table", "segment_efforts") in client.queries[0]
    efforts = store.efforts(segment_ids=[38])
    assert efforts[0].seconds == 255.17 and efforts[0].wkg == 4.9
    assert ("in_", "segment_id", [38]) in client.queries[1]
    store.save_segments([Segment(38, "Titans Grove Forward", "KOM")])
    assert store.segments()[38].kind == "KOM"
