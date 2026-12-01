"""Opaque config entry unique id (1.2): the one-time migration and the config flow.

Runs on a real Home Assistant with pytest-homeassistant-custom-component (``hass``,
``MockConfigEntry``, entity and device registries); skipped without it.
"""

from __future__ import annotations

from datetime import date
import re
from unittest.mock import patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.fddb import async_migrate_entry, config_flow
from custom_components.fddb.const import DOMAIN
from custom_components.fddb.parser import DiaryDay, FddbConnectionError
from homeassistant.config_entries import HANDLERS, SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

LOGIN = "Someone@Example.com"
OLD_ID = LOGIN.lower()  # what 1.1 used as the unique id
NEW_ID = config_flow.account_unique_id(LOGIN)

# (platform, key, entity id) of a few entities as 1.1 registered them.
ENTITIES = [
    ("sensor", "calories", "sensor.fddb_calories_today"),
    ("sensor", "fat", "sensor.fddb_fat_today"),
    ("number", "goal", "number.fddb_daily_calorie_goal"),
    ("binary_sensor", "problem", "binary_sensor.fddb_problem"),
]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load the integration from custom_components."""


@pytest.fixture(autouse=True)
def real_flow_handler(monkeypatch):
    """Use this package's config flow.

    The older unit tests load a second copy of the package (``fddb_ha``); its flow class
    registers itself for the domain too, so point Home Assistant back at the real one.
    """
    monkeypatch.setitem(HANDLERS, DOMAIN, config_flow.FddbConfigFlow)


class FakeClient:
    """fddb.info without the network: every day has 100 kcal, the profile cannot be read."""

    def __init__(self, session, username, password):
        self.username = username

    async def validate(self):
        return None

    async def fetch_day(self, day: date) -> DiaryDay:
        return DiaryDay(day=day, calories=100.0)

    async def fetch_profile(self):
        raise FddbConnectionError("no profile in this test")


@pytest.fixture
def fake_fddb():
    with (
        patch("custom_components.fddb.FddbClient", FakeClient),
        patch("custom_components.fddb.config_flow.FddbClient", FakeClient),
    ):
        yield


def _old_entry(hass: HomeAssistant, hass_storage, unique_id: str | None = OLD_ID):
    """A config entry as 1.1 created it, plus its storage (backfill done: no background job)."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="FDDB",
        unique_id=unique_id,
        data={CONF_USERNAME: LOGIN, CONF_PASSWORD: "secret"},
        version=1,
        minor_version=1,
    )
    entry.add_to_hass(hass)
    hass_storage[f"{DOMAIN}.{entry.entry_id}"] = {
        "version": 1,
        "minor_version": 1,
        "key": f"{DOMAIN}.{entry.entry_id}",
        "data": {"backfilled": True},
    }
    return entry


def _old_registry(hass: HomeAssistant, entry, prefix: str, device_id_value: str):
    """Device and entities registered by 1.1, with user customisations (name, area)."""
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    area = ar.async_get(hass).async_create("Kitchen")
    device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, device_id_value)},
        name="FDDB",
    )
    device_registry.async_update_device(device.id, name_by_user="Food diary", area_id=area.id)
    for platform, key, entity_id in ENTITIES:
        entity_registry.async_get_or_create(
            platform,
            DOMAIN,
            f"{prefix}_{key}",
            config_entry=entry,
            device_id=device.id,
            suggested_object_id=entity_id.split(".", 1)[1],
        )
    return device, area


def _snapshot(hass: HomeAssistant, entry):
    entities = {
        e.entity_id: e.unique_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    devices = [
        (d.id, d.identifiers)
        for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    ]
    return entry.unique_id, entry.version, entry.minor_version, entities, devices


def test_account_unique_id_is_opaque_and_stable():
    assert re.fullmatch(r"[0-9a-f]{16}", NEW_ID)
    assert config_flow.account_unique_id(" someone@example.COM ") == NEW_ID
    assert config_flow.account_unique_id("someone.else@example.com") != NEW_ID


async def test_migration_moves_the_ids_and_keeps_entity_ids(hass, hass_storage, fake_fddb):
    entry = _old_entry(hass, hass_storage)
    device, area = _old_registry(hass, entry, OLD_ID, OLD_ID)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert (entry.version, entry.minor_version) == (1, 2)
    assert entry.unique_id == NEW_ID

    entity_registry = er.async_get(hass)
    for platform, key, entity_id in ENTITIES:
        registered = entity_registry.async_get(entity_id)
        assert registered is not None, entity_id  # same entity id as before
        assert registered.unique_id == f"{NEW_ID}_{key}"
        assert registered.device_id == device.id
        assert entity_registry.async_get_entity_id(platform, DOMAIN, f"{OLD_ID}_{key}") is None
    # The live entity uses the migrated registry entry (no "_2" duplicate was created).
    assert hass.states.get("sensor.fddb_calories_today").state == "100.0"
    entries = er.async_entries_for_config_entry(entity_registry, entry.entry_id)
    assert not [e.entity_id for e in entries if e.entity_id.endswith("_2")]
    # Nothing in the registries contains the login any more.
    assert all("someone" not in e.unique_id for e in entries)

    device_registry = dr.async_get(hass)
    [migrated] = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
    assert migrated.id == device.id  # the same device, with the user's name and area
    assert migrated.identifiers == {(DOMAIN, NEW_ID)}
    assert migrated.name_by_user == "Food diary"
    assert migrated.area_id == area.id


async def test_second_migration_run_changes_nothing(hass, hass_storage, fake_fddb):
    entry = _old_entry(hass, hass_storage)
    _old_registry(hass, entry, OLD_ID, OLD_ID)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    before = _snapshot(hass, entry)

    assert await async_migrate_entry(hass, entry)

    assert _snapshot(hass, entry) == before


async def test_interrupted_migration_is_completed(hass, hass_storage):
    # Registries already migrated, but the entry itself still at 1.1 with the old id.
    entry = _old_entry(hass, hass_storage)
    device, _area = _old_registry(hass, entry, NEW_ID, NEW_ID)

    assert await async_migrate_entry(hass, entry)

    unique_id, version, minor, entities, devices = _snapshot(hass, entry)
    assert (unique_id, version, minor) == (NEW_ID, 1, 2)
    assert entities == {entity_id: f"{NEW_ID}_{key}" for _p, key, entity_id in ENTITIES}
    assert devices == [(device.id, {(DOMAIN, NEW_ID)})]


async def test_migration_of_an_entry_without_unique_id(hass, hass_storage):
    # entity.py built "None_<key>" and used the entry id for the device in that case.
    entry = _old_entry(hass, hass_storage, unique_id=None)
    device, _area = _old_registry(hass, entry, "None", entry.entry_id)

    assert await async_migrate_entry(hass, entry)

    unique_id, _version, minor, entities, devices = _snapshot(hass, entry)
    assert (unique_id, minor) == (NEW_ID, 2)
    assert entities == {entity_id: f"{NEW_ID}_{key}" for _p, key, entity_id in ENTITIES}
    assert devices == [(device.id, {(DOMAIN, NEW_ID)})]


async def test_entry_from_a_newer_major_version_is_refused(hass, hass_storage):
    entry = MockConfigEntry(domain=DOMAIN, unique_id=NEW_ID, data={}, version=2)
    entry.add_to_hass(hass)
    assert not await async_migrate_entry(hass, entry)


async def test_new_entry_uses_the_opaque_unique_id(hass, fake_fddb):
    with patch("custom_components.fddb.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        assert result["type"] is FlowResultType.FORM
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_USERNAME: f" {LOGIN} ", CONF_PASSWORD: "secret"}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.unique_id == NEW_ID
    assert (entry.version, entry.minor_version) == (1, 2)  # no migration at the next start
    assert entry.title == "FDDB"
    assert entry.data == {CONF_USERNAME: LOGIN, CONF_PASSWORD: "secret"}


async def test_same_account_twice_is_aborted(hass, fake_fddb):
    MockConfigEntry(
        domain=DOMAIN,
        unique_id=NEW_ID,
        data={CONF_USERNAME: LOGIN, CONF_PASSWORD: "secret"},
        version=1,
        minor_version=2,
    ).add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: "SOMEONE@example.com", CONF_PASSWORD: "other"}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth_updates_the_migrated_entry(hass, hass_storage, fake_fddb):
    entry = _old_entry(hass, hass_storage)
    _old_registry(hass, entry, OLD_ID, OLD_ID)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new secret"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_PASSWORD] == "new secret"
    assert entry.unique_id == NEW_ID
    assert entry.state is ConfigEntryState.LOADED
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1
