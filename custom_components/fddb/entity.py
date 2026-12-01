"""Base entity for FDDB."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DIARY_WEB_URL, DOMAIN
from .coordinator import FddbCoordinator


class FddbEntity(CoordinatorEntity[FddbCoordinator]):
    """Common device info and unique ids."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: FddbCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        # The opaque account id (see config_flow.account_unique_id), never the login.
        base = entry.unique_id or entry.entry_id
        self._attr_unique_id = f"{base}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, base)},
            # Fixed name: the entry title is the login (often an e-mail address), which must
            # not end up in the device name or in the entity ids derived from it.
            name="FDDB",
            manufacturer="FDDB",
            model="Food diary",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=DIARY_WEB_URL,
        )
