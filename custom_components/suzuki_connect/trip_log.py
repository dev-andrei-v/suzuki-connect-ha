"""Trips kept in Home Assistant. Not in upstream: added by the homeassistant-setup fork.

Suzuki deletes old trips, so every month of trips it returns is merged into a
store in Home Assistant (``.storage/suzuki_connect.trips.<entry id>``) and never
taken out of it: a trip that disappears from Suzuki stays here. On the first
fetch, every month Suzuki still has is read once, back to the account's first
trip, so nothing it still has is lost.

WebSocket ``suzuki_connect/trips`` with ``month`` (yyyy-MM) returns one month of
a car's trips from this store, for the panel. The same store keeps the names and
categories people give trips and their saved places (``suzuki_connect/trip_note``,
``suzuki_connect/places``), and ``suzuki_connect/sync`` asks Suzuki for the latest
status and trips now.
"""
from __future__ import annotations

import logging
from datetime import date

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .fuel import trip_consumption
from .pysuzukiconnect.models import DrivingHistory

_LOGGER = logging.getLogger(__name__)
SAVE_DELAY = 10  # seconds
BACKFILL_MONTHS = 36  # how far back the first fetch reads at most


def _key(trip: dict) -> str:
    return str(trip.get("tripDetailsID") or f"{trip.get('startDate')} {trip.get('startTime')} {trip.get('contractID')}")


def merge(old: dict | None, new: dict) -> dict:
    """Suzuki's month (``result.data``) plus every trip only the stored copy still has."""
    if not old:
        return new
    seen = {_key(t) for day in new.get("tripDetails") or [] for t in day.get("tripList") or []}
    days = {d.get("tripDate"): {**d, "tripList": list(d.get("tripList") or [])} for d in new.get("tripDetails") or []}
    for day in old.get("tripDetails") or []:
        for trip in day.get("tripList") or []:
            if _key(trip) not in seen:
                days.setdefault(day.get("tripDate"), {"tripDate": day.get("tripDate"), "tripList": []})["tripList"].append(trip)
    out = {**new, "tripDetails": sorted(days.values(), key=lambda d: str(d.get("tripDate")), reverse=True)}
    out.setdefault("tripStartFrom", old.get("tripStartFrom"))
    return out


def months_back(first: str | None, today: date, limit: int = BACKFILL_MONTHS) -> list[str]:
    """yyyy-MM from this month back to ``first`` (or ``limit`` months), newest first."""
    out, y, m = [], today.year, today.month
    while len(out) < limit:
        month = f"{y:04d}-{m:02d}"
        if first and month < first:
            break
        out.append(month)
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out


class TripLog:
    """The stored months, raw as Suzuki sent them, merged."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict] = Store(hass, 1, f"{DOMAIN}.trips.{entry_id}")
        self.months: dict[str, dict] = {}
        self.backfilled = False
        self.notes: dict[str, dict] = {}  # trip id -> {"name", "category"}
        self.places: list[dict] = []  # {"name", "lat", "lon", "radius", "icon"}

    async def async_load(self) -> dict[str, DrivingHistory]:
        stored = await self._store.async_load() or {}
        self.months = stored.get("months") or {}
        self.backfilled = bool(stored.get("backfilled"))
        self.notes = stored.get("notes") or {}
        self.places = stored.get("places") or []
        return {m: DrivingHistory.from_response({"result": {"data": raw}}) for m, raw in self.months.items()}

    def keep(self, month: str, history: DrivingHistory) -> DrivingHistory:
        """Stores the month and returns it with the trips Suzuki no longer has."""
        raw = merge(self.months.get(month), history.raw or {})
        if raw != self.months.get(month):
            self.months[month] = raw
            self._store.async_delay_save(self._data, SAVE_DELAY)
        return DrivingHistory.from_response({"result": {"data": raw}})

    def mark_backfilled(self) -> None:
        self.backfilled = True
        self._store.async_delay_save(self._data, SAVE_DELAY)

    def _data(self) -> dict:
        return {"months": self.months, "backfilled": self.backfilled, "notes": self.notes, "places": self.places}

    def set_note(self, trip_id: str, name: str | None, category: str | None) -> None:
        note = {k: v.strip() for k, v in (("name", name), ("category", category)) if v and v.strip()}
        if note:
            self.notes[trip_id] = note
        else:
            self.notes.pop(trip_id, None)
        self._store.async_delay_save(self._data, SAVE_DELAY)

    def set_places(self, places: list[dict]) -> None:
        self.places = places
        self._store.async_delay_save(self._data, SAVE_DELAY)

    async def async_flush(self) -> None:
        await self._store.async_save(self._data())


def _point(raw: dict, end: str) -> list[float] | None:
    """Where a trip started or ended (TRIP_START_LAT/LONG, TRIP_END_LAT/LONG), or None."""
    try:
        lat, lon = float(raw[f"TRIP_{end}_LAT"]), float(raw[f"TRIP_{end}_LONG"])
    except (KeyError, TypeError, ValueError):
        return None
    return [lat, lon] if (lat, lon) != (0, 0) else None


@callback
def async_register(hass: HomeAssistant) -> None:
    for command in (ws_trips, ws_trip_note, ws_places, ws_sync):
        websocket_api.async_register_command(hass, command)


def _coordinators(hass: HomeAssistant, entry_id: str | None = None):
    for entry in hass.config_entries.async_entries(DOMAIN):
        coordinator = getattr(entry, "runtime_data", None)
        if coordinator is not None and (not entry_id or entry.entry_id == entry_id):
            yield entry, coordinator


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/trips", vol.Required("month"): vol.Match(r"^\d{4}-\d{2}$"), vol.Optional("entry_id"): str})
@websocket_api.async_response
async def ws_trips(hass: HomeAssistant, connection, msg) -> None:
    """One month of trips per car, from the store (no call to Suzuki)."""
    out = []
    for entry, coordinator in _coordinators(hass, msg.get("entry_id")):
        notes = coordinator.trip_log.notes
        history = coordinator.trip_month(msg["month"])
        for cid, vehicle in coordinator.vehicles.items():
            trips = history.for_contract(cid, only_vehicle=len(coordinator.vehicles) <= 1) if history else []
            out.append({"car": vehicle.brand, "contract_id": cid, "entry_id": entry.entry_id, "first_month": coordinator.first_trip_month, "places": coordinator.trip_log.places, "trips": [
                {
                    "id": t.trip_id, "label": (t.raw or {}).get("trip_label_type") or None,
                    **notes.get(t.trip_id or "", {}),
                    "start": (s := coordinator.vehicle_time(t.start)) and s.isoformat(),
                    "end": (e := coordinator.vehicle_time(t.end)) and e.isoformat(),
                    "distance": t.distance, "distance_unit": t.distance_unit, "minutes": t.duration_minutes,
                    "consumption": trip_consumption(t), "consumption_unit": t.average_consumption_unit,
                    "start_odometer": t.start_odometer, "end_odometer": t.end_odometer,
                    "from": _point(t.raw, "START"), "to": _point(t.raw, "END"),
                }
                for t in trips
            ]})
    connection.send_result(msg["id"], out)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/trip_note", vol.Required("trip"): str, vol.Optional("name"): vol.Any(None, vol.All(str, vol.Length(max=80))), vol.Optional("category"): vol.Any(None, vol.All(str, vol.Length(max=40))), vol.Optional("entry_id"): str})
@websocket_api.async_response
async def ws_trip_note(hass: HomeAssistant, connection, msg) -> None:
    """Names or categorizes a trip. Empty values remove the note. Kept in Home Assistant only."""
    for _entry, coordinator in _coordinators(hass, msg.get("entry_id")):
        coordinator.trip_log.set_note(msg["trip"], msg.get("name"), msg.get("category"))
    connection.send_result(msg["id"], None)


PLACE = vol.Schema({vol.Required("name"): vol.All(str, vol.Length(min=1, max=60)), vol.Required("lat"): vol.Coerce(float), vol.Required("lon"): vol.Coerce(float), vol.Optional("radius", default=150): vol.All(vol.Coerce(float), vol.Range(min=30, max=2000)), vol.Optional("icon", default="mdi:map-marker"): str})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/places", vol.Required("places"): [PLACE], vol.Optional("entry_id"): str})
@websocket_api.async_response
async def ws_places(hass: HomeAssistant, connection, msg) -> None:
    """Replaces the saved places (named spots trips are titled by)."""
    for _entry, coordinator in _coordinators(hass, msg.get("entry_id")):
        coordinator.trip_log.set_places(msg["places"])
    connection.send_result(msg["id"], None)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/sync", vol.Optional("entry_id"): str})
@websocket_api.async_response
async def ws_sync(hass: HomeAssistant, connection, msg) -> None:
    """Asks Suzuki now for the car list, status and latest trips. Suzuki only has
    what the car last sent; this does not wake the car."""
    polled = None
    for _entry, coordinator in _coordinators(hass, msg.get("entry_id")):
        coordinator.force_sync()
        await coordinator.async_refresh()
        polled = coordinator.last_polled
    connection.send_result(msg["id"], {"last_polled": polled.isoformat() if polled else None})
