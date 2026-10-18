"""Route names from ZwiftPower's route ids."""

from __future__ import annotations

from zracing import routes
from zracing.providers import mapping


def test_known_ids_name_the_route_and_world():
    route = routes.lookup("1600198346")
    assert route is not None and route.label == "Croissant, France"
    assert routes.lookup(1600198346 - 2**32) == route  # printed as a signed int


def test_unknown_or_missing_ids_name_nothing():
    for value in (None, "", "abc", "12"):
        assert routes.lookup(value) is None


def test_the_profile_row_gives_the_detection_its_route_and_distance():
    row = {"zid": "5736550", "zwid": 1, "event_date": 1792000000, "rt": "1600198346",
           "distance": "22", "laps": "2"}
    detection = mapping.detection_from_profile_row(row, 1)
    assert detection.route == "Croissant, France" and detection.distance_km == 22.0
    assert mapping.detection_from_profile_row(row | {"rt": "0"}, 1).route is None
