"""Trips kept in Home Assistant: nothing Suzuki deletes is lost, nothing is stored twice."""
from datetime import date

from custom_components.suzuki_connect.pysuzukiconnect.models import DrivingHistory
from custom_components.suzuki_connect.trip_log import TripLog, merge, months_back


def _trip(i, day):
    return {"tripDetailsID": str(i), "startDate": day, "startTime": "08:00", "endDate": day, "endTime": "08:20", "tripDistance": 10}


def _month(*days):
    return {"tripStartFrom": "2026-10", "tripDetails": [{"tripDate": d, "tripList": t} for d, t in days]}


def _ids(raw):
    return sorted(t["tripDetailsID"] for d in raw["tripDetails"] for t in d["tripList"])


def test_merge_keeps_deleted_trips_once():
    old = _month(("2026-12-20", [_trip(1, "2026-12-20")]), ("2026-12-21", [_trip(2, "2026-12-21")]))
    new = _month(("2026-12-28", [_trip(3, "2026-12-28")]), ("2026-12-21", [_trip(2, "2026-12-21")]))
    out = merge(old, new)
    assert _ids(out) == ["1", "2", "3"]
    assert [d["tripDate"] for d in out["tripDetails"]] == ["2026-12-28", "2026-12-21", "2026-12-20"]


def test_months_back():
    assert months_back("2026-10", date(2026, 12, 29)) == ["2026-12", "2026-11", "2026-10"]
    assert months_back("2027-01", date(2026, 12, 29)) == []


async def test_trips_survive_a_restart(hass):
    def hist(raw):
        return DrivingHistory.from_response({"result": {"data": raw}})

    log = TripLog(hass, "entry")
    await log.async_load()
    log.keep("2026-12", hist(_month(("2026-12-20", [_trip(1, "2026-12-20")]))))
    kept = log.keep("2026-12", hist(_month(("2026-12-28", [_trip(3, "2026-12-28")]))))
    assert sorted(t.trip_id for t in kept.trips) == ["1", "3"]
    await log.async_flush()
    again = await TripLog(hass, "entry").async_load()
    assert sorted(t.trip_id for t in again["2026-12"].trips) == ["1", "3"]


async def test_names_categories_and_places_survive_a_restart(hass):
    log = TripLog(hass, "entry")
    await log.async_load()
    log.set_note("7", "Groceries", "Shopping")
    log.set_note("8", "Gym", None)
    log.set_note("8", "", "")
    log.set_places([{"name": "Gym", "lat": 44.4, "lon": 26.1, "radius": 150, "icon": "mdi:dumbbell"}])
    await log.async_flush()

    again = TripLog(hass, "entry")
    await again.async_load()
    assert again.notes == {"7": {"name": "Groceries", "category": "Shopping"}}
    assert [p["name"] for p in again.places] == ["Gym"]
