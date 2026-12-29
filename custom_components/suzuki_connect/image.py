"""Picture of the car, as the Suzuki app shows it. Added in this fork (dev-andrei-v) for the S-Cross and other petrol cars.

Suzuki gives the picture as a link that stops working after 10 minutes, so it is
downloaded as soon as a fresh vehicle list brings a link, and kept in memory.
It is downloaded again only when Suzuki changes the picture.
"""
from __future__ import annotations

import logging

from homeassistant.components.image import ImageEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import SuzukiConfigEntry
from .entity import SuzukiConnectEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SuzukiConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(SuzukiPicture(hass, coordinator, cid) for cid in coordinator.vehicles)


class SuzukiPicture(SuzukiConnectEntity, ImageEntity):
    """The car's picture, in its own colour."""

    _attr_translation_key = "picture"
    _attr_content_type = "image/png"

    def __init__(self, hass: HomeAssistant, coordinator, contract_id: int) -> None:
        SuzukiConnectEntity.__init__(self, coordinator, contract_id, "picture")
        ImageEntity.__init__(self, hass)
        self._picture: bytes | None = None
        self._version: str | None = None  # which picture the bytes are
        self._busy = False

    @property
    def available(self) -> bool:
        return self._picture is not None

    def _wanted(self) -> tuple[str | None, str | None]:
        vehicle = self.coordinator.vehicles.get(self.contract_id)
        raw = vehicle.raw if vehicle else {}
        url = raw.get("VEHICLE_IMAGE") or None
        # The link is signed anew each time; the file name and date say which picture it is.
        return url, f"{(url or '').split('?')[0]} {raw.get('img_last_update_date')}"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        await self._download()

    @callback
    def _handle_coordinator_update(self) -> None:
        super()._handle_coordinator_update()
        if self._wanted()[1] != self._version and not self._busy:
            self.hass.async_create_task(self._download())

    async def _download(self) -> None:
        url, version = self._wanted()
        if not url or version == self._version or self._busy:
            return
        self._busy = True
        try:
            response = await self._client.get(url, timeout=20, follow_redirects=True)
            response.raise_for_status()
            kind = response.headers.get("content-type", "").split(";")[0]
            if not kind.startswith("image/"):
                raise ValueError(f"not a picture: {kind}")
            self._picture, self._version, self._attr_content_type = response.content, version, kind
            self._attr_image_last_updated = dt_util.utcnow()
            self.async_write_ha_state()
        except Exception as err:  # noqa: BLE001 - a missing picture must not break anything else
            _LOGGER.debug("Car picture not downloaded: %s", err)
        finally:
            self._busy = False

    async def async_image(self) -> bytes | None:
        return self._picture
