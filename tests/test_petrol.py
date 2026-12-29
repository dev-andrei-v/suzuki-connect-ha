"""Petrol cars (seen on an S-Cross): -999 means "no value", and the tank is read from ``fuel``."""
from custom_components.suzuki_connect.pysuzukiconnect.models import VehicleStatus

# What an S-Cross sent, from its diagnostics (identifying fields left out).
S_CROSS = {
    "fuel": 94.5, "ignition_status": 0, "opendoor_st": 1, "doorlock_st": 0, "prbrk_st": 1,
    "driving_range": 623, "driving_range_unit": "km", "mileage": 35241,
    "averageConsumption": 5.7, "averageConsumptionUnit": "L/100km",
    "remainingChargingTime": -999, "charge_st": -999, "currentChargeLevel": -999,
}


def test_petrol_car_status():
    s = VehicleStatus.from_dashboard({"user_data": S_CROSS, "lut": "2026-12-27 05:29:29"})
    assert s.fuel_level == 94.5
    assert (s.range, s.odometer, s.average_consumption) == (623, 35241, 5.7)
    assert (s.doors_locked, s.doors_open, s.handbrake_on, s.ignition_on) == (True, False, True, False)


def test_minus_999_is_no_value():
    s = VehicleStatus.from_dashboard({"user_data": S_CROSS})
    assert s.state_of_charge is None
    assert s.is_charging is None and s.charger_connected is None
    assert s.remaining_charge_minutes is None
