"""The FDDB food diary integration."""

from __future__ import annotations

from datetime import date
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .api import FddbClient
from .config_flow import account_unique_id
from .const import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_DATE,
    DOMAIN,
    SERVICE_GET_DIARY,
    SERVICE_REFRESH,
    STORAGE_VERSION,
)
from .coordinator import FddbCoordinator, fddb_today
from .parser import FddbError

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.BINARY_SENSOR, Platform.NUMBER, Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type FddbConfigEntry = ConfigEntry[FddbCoordinator]

SERVICE_SCHEMA_REFRESH = vol.Schema({vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string})
SERVICE_SCHEMA_GET_DIARY = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Optional(ATTR_DATE): cv.date,
    }
)


async def async_refresh_or_raise(coordinator: FddbCoordinator) -> None:
    """Refresh now and raise when this refresh could not read fddb.info.

    A failed poll keeps the last known values (the update still counts as a success for the
    coordinator), so ``last_update_success`` alone does not show it: the error counter does.
    """
    errors_before = coordinator.total_errors
    await coordinator.async_refresh()
    if coordinator.total_errors > errors_before or not coordinator.last_update_success:
        error = coordinator.last_error or str(coordinator.last_exception)
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="refresh_failed",
            translation_placeholders={"error": error},
        )


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions once for all entries."""

    def _coordinators(call: ServiceCall) -> list[FddbCoordinator]:
        entry_id = call.data.get(ATTR_CONFIG_ENTRY_ID)
        entries = [
            e
            for e in hass.config_entries.async_entries(DOMAIN)
            if e.state is ConfigEntryState.LOADED and (entry_id is None or e.entry_id == entry_id)
        ]
        if not entries:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="no_loaded_entry"
            )
        return [e.runtime_data for e in entries]

    async def handle_refresh(call: ServiceCall) -> None:
        for coordinator in _coordinators(call):
            await async_refresh_or_raise(coordinator)

    async def handle_get_diary(call: ServiceCall) -> ServiceResponse:
        coordinators = _coordinators(call)
        if len(coordinators) > 1:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="multiple_entries"
            )
        day: date = call.data.get(ATTR_DATE) or fddb_today()
        if day > fddb_today():
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="future_date")
        try:
            diary = await coordinators[0].async_get_day(day)
        except FddbError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="refresh_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        return diary.as_dict()

    hass.services.async_register(
        DOMAIN, SERVICE_REFRESH, handle_refresh, schema=SERVICE_SCHEMA_REFRESH
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_DIARY,
        handle_get_diary,
        schema=SERVICE_SCHEMA_GET_DIARY,
        supports_response=SupportsResponse.ONLY,
    )
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate an old config entry.

    1.1 -> 1.2: the unique id was the lower-cased login (often an e-mail address) and entity
    unique ids and the device identifier were built from it. All three move to the opaque
    ``account_unique_id``. The registry entries are updated in place, so entity ids, names,
    areas and history stay as they are.
    """
    if entry.version > 1:
        # Written by a newer version of the integration (downgrade): not supported.
        return False
    if entry.version == 1 and entry.minor_version < 2:
        new_id = account_unique_id(entry.data[CONF_USERNAME])
        # Exactly how entity.py built the ids before (also for an entry without a unique id).
        old_prefix = f"{entry.unique_id}_"
        new_prefix = f"{new_id}_"

        @callback
        def _migrate_entity(entity_entry: er.RegistryEntry) -> dict[str, Any] | None:
            if not entity_entry.unique_id.startswith(old_prefix):
                return None  # already migrated (or not ours)
            key = entity_entry.unique_id.removeprefix(old_prefix)
            return {"new_unique_id": f"{new_prefix}{key}"}

        await er.async_migrate_entries(hass, entry.entry_id, _migrate_entity)

        # The same device keeps its user-set name and area; only the identifier changes.
        device_registry = dr.async_get(hass)
        old_identifier = (DOMAIN, entry.unique_id or entry.entry_id)
        for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
            if old_identifier in device.identifiers:
                device_registry.async_update_device(device.id, new_identifiers={(DOMAIN, new_id)})

        hass.config_entries.async_update_entry(entry, unique_id=new_id, minor_version=2)
        _LOGGER.debug("Migrated config entry to version %s.%s", entry.version, entry.minor_version)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: FddbConfigEntry) -> bool:
    """Set up FDDB from a config entry."""
    client = FddbClient(
        async_create_clientsession(hass),
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
    )
    coordinator = FddbCoordinator(hass, entry, client)
    await coordinator.async_load()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.async_start_background_jobs()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the stored history of a removed entry (Home Assistant keeps the file otherwise)."""
    await Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}").async_remove()


async def async_unload_entry(hass: HomeAssistant, entry: FddbConfigEntry) -> bool:
    """Unload a config entry."""
    await entry.runtime_data.async_flush()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
