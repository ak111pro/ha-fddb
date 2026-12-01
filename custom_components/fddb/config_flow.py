"""Config flow for FDDB."""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import FddbClient
from .const import (
    CONF_UPDATE_INTERVAL,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    MAX_UPDATE_INTERVAL,
    MIN_UPDATE_INTERVAL,
)
from .parser import FddbAuthError, FddbConnectionError, FddbError

_LOGGER = logging.getLogger(__name__)

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): TextSelector(
            TextSelectorConfig(type=TextSelectorType.TEXT, autocomplete="username")
        ),
        vol.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
        ),
    }
)


def account_unique_id(username: str) -> str:
    """The config entry's unique id for a login: opaque, but the same for the same account.

    The login is often an e-mail address, which must not be the unique id (it ends up in the
    entity and device registries). The pages this integration reads show no numeric account id,
    so the id is a hash of the normalised login; adding the same account twice is still detected.
    """
    return hashlib.sha256(username.strip().lower().encode()).hexdigest()[:16]


class FddbConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for FDDB."""

    VERSION = 1
    # 1.2: the unique id is account_unique_id(login) instead of the lower-cased login itself
    # (migrated in async_migrate_entry).
    MINOR_VERSION = 2

    async def _validate(self, username: str, password: str) -> dict[str, str]:
        # A session of its own (fddb.info's login cookie must not end up in the shared one),
        # detached again right after the check: outside an entry setup Home Assistant would only
        # clean it up at shutdown.
        session = async_create_clientsession(self.hass, auto_cleanup=False)
        client = FddbClient(session, username, password)
        try:
            await client.validate()
        except FddbAuthError:
            return {"base": "invalid_auth"}
        except FddbConnectionError:
            return {"base": "cannot_connect"}
        except FddbError:
            _LOGGER.exception("Unexpected answer from fddb.info")
            return {"base": "unexpected_page"}
        finally:
            session.detach()
        return {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            await self.async_set_unique_id(account_unique_id(username))
            self._abort_if_unique_id_configured()
            errors = await self._validate(username, user_input[CONF_PASSWORD])
            if not errors:
                return self.async_create_entry(
                    # Not the login: it may be an e-mail address. Users can rename the entry.
                    title="FDDB",
                    data={CONF_USERNAME: username, CONF_PASSWORD: user_input[CONF_PASSWORD]},
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._validate(entry.data[CONF_USERNAME], user_input[CONF_PASSWORD])
            if not errors:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {vol.Required(CONF_PASSWORD): USER_SCHEMA.schema[CONF_PASSWORD]}
            ),
            description_placeholders={"username": entry.data[CONF_USERNAME]},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> FddbOptionsFlow:
        return FddbOptionsFlow()


class FddbOptionsFlow(OptionsFlowWithReload):
    """Options: polling interval."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_UPDATE_INTERVAL,
                    default=self.config_entry.options.get(
                        CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL
                    ),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_UPDATE_INTERVAL,
                        max=MAX_UPDATE_INTERVAL,
                        step=5,
                        unit_of_measurement="min",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
