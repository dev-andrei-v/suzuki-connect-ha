"""Petrol and hybrid cars. Added in this fork (dev-andrei-v) for the S-Cross and other petrol cars.

Upstream is written for the electric e Vitara. On a petrol car (seen on an S-Cross)
Suzuki sends -999 for every battery and charging field and reports the tank in
``fuel`` (percent), so for any car whose FUEL_TYPE is not "EV":

- the entities that only make sense on an electric car are not created, and are
  removed from the entity registry when an earlier version created them;
- Fuel level is added, and the range is named "Fuel range";
- the body readings a petrol car does report (handbrake, headlights, hazard
  lights, consumption) are switched on once. A reading the owner switched off
  stays off.
"""
from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN

EV_ONLY: dict[str, frozenset[str]] = {
    "sensor": frozenset({"state_of_charge", "remaining_charge_time", "energy_remaining", "energy_to_target", "last_charge"}),
    "binary_sensor": frozenset({"charging", "charger_connected", "battery_preconditioning", "charge_schedule"}),
    "calendar": frozenset({"charging_history"}),
    "number": frozenset({"battery_capacity", "charge_target"}),
}
FUEL_ON: dict[str, frozenset[str]] = {
    "sensor": frozenset({"average_consumption"}),
    "binary_sensor": frozenset({"handbrake", "headlights", "hazard"}),
}


def is_ev(coordinator, contract_id: int) -> bool:
    return coordinator.vehicles[contract_id].is_ev


def keep(coordinator, contract_id: int, platform: str, key: str) -> bool:
    """Whether this car gets the entity with this key."""
    return is_ev(coordinator, contract_id) or key not in EV_ONLY.get(platform, ())


def tidy_registry(hass: HomeAssistant, coordinator) -> None:
    """Brings entities created by upstream in line with the rules above."""
    reg = er.async_get(hass)
    for cid in coordinator.vehicles:
        if is_ev(coordinator, cid):
            continue
        for platform, keys in EV_ONLY.items():
            for key in keys:
                if entity_id := reg.async_get_entity_id(platform, DOMAIN, f"{cid}_{key}"):
                    reg.async_remove(entity_id)
        for platform, keys in FUEL_ON.items():
            for key in keys:
                entity_id = reg.async_get_entity_id(platform, DOMAIN, f"{cid}_{key}")
                if entity_id and reg.async_get(entity_id).disabled_by is er.RegistryEntryDisabler.INTEGRATION:
                    reg.async_update_entity(entity_id, disabled_by=None)
        # sensor.<car>_battery_range was named before the car was known to run on petrol.
        entity_id = reg.async_get_entity_id("sensor", DOMAIN, f"{cid}_range")
        if entity_id and entity_id.endswith("_battery_range"):
            new_id = entity_id.removesuffix("_battery_range") + "_fuel_range"
            if reg.async_get(new_id) is None:
                reg.async_update_entity(entity_id, new_entity_id=new_id)
