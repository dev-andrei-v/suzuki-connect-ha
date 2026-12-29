"""Trips kept in Home Assistant. Added in this fork (dev-andrei-v) for the S-Cross and other petrol cars.

Suzuki deletes old trips, so every month of trips it returns is merged into a
store in Home Assistant (``.storage/suzuki_connect.trips.<entry id>``) and never
taken out of it: a trip that disappears from Suzuki stays here. On the first
fetch, every month Suzuki still has is read once, back to the account's first
trip, so nothing it still has is lost.

WebSocket ``suzuki_connect/trips`` with ``month`` (yyyy-MM) returns one month of
a car's trips from this store, for the panel.
"""
from __future__ import annotations

import logging
from datetime import date

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from .const import DOMAIN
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

    async def async_load(self) -> dict[str, DrivingHistory]:
        stored = await self._store.async_load() or {}
        self.months = stored.get("months") or {}
        self.backfilled = bool(stored.get("backfilled"))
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
        return {"months": self.months, "backfilled": self.backfilled}

    async def async_flush(self) -> None:
        await self._store.async_save(self._data())


@callback
def async_register(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_trips)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/trips", vol.Required("month"): vol.Match(r"^\d{4}-\d{2}$"), vol.Optional("entry_id"): str})
@websocket_api.async_response
async def ws_trips(hass: HomeAssistant, connection, msg) -> None:
    """One month of trips per car, from the store (no call to Suzuki)."""
    out = []
    for entry in hass.config_entries.async_entries(DOMAIN):
        coordinator = getattr(entry, "runtime_data", None)
        if coordinator is None or (msg.get("entry_id") and entry.entry_id != msg["entry_id"]):
            continue
        history = coordinator.trip_month(msg["month"])
        for cid, vehicle in coordinator.vehicles.items():
            trips = history.for_contract(cid, only_vehicle=len(coordinator.vehicles) <= 1) if history else []
            out.append({"car": vehicle.brand, "contract_id": cid, "first_month": coordinator.first_trip_month, "trips": [
                {
                    "start": (s := coordinator.vehicle_time(t.start)) and s.isoformat(),
                    "end": (e := coordinator.vehicle_time(t.end)) and e.isoformat(),
                    "distance": t.distance, "distance_unit": t.distance_unit, "minutes": t.duration_minutes,
                    "consumption": t.average_consumption, "consumption_unit": t.average_consumption_unit,
                    "start_odometer": t.start_odometer, "end_odometer": t.end_odometer,
                }
                for t in trips
            ]})
    connection.send_result(msg["id"], out)
