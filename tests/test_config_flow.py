"""Config flow: the HTTP session used to check the credentials is released after the check.

Needs Home Assistant itself (skipped without it), see the README's development section.
"""

from __future__ import annotations

import asyncio
import importlib
import sys

import pytest

pytest.importorskip("homeassistant")


class FakeSession:
    def __init__(self):
        self.detached = 0

    def detach(self):
        self.detached += 1


@pytest.fixture
def flow_env(fddb_ha, monkeypatch):
    config_flow = importlib.import_module(f"{fddb_ha}.config_flow")
    parser = sys.modules[f"{fddb_ha}.parser"]
    created = []

    def create_session(hass, **kwargs):
        session = FakeSession()
        created.append((session, kwargs))
        return session

    outcome = {"error": None}

    class FakeClient:
        def __init__(self, session, username, password):
            self.session = session

        async def validate(self):
            if outcome["error"] is not None:
                raise outcome["error"]

    monkeypatch.setattr(config_flow, "async_create_clientsession", create_session)
    monkeypatch.setattr(config_flow, "FddbClient", FakeClient)

    def validate(error=None):
        outcome["error"] = error
        flow = config_flow.FddbConfigFlow()
        flow.hass = object()
        return asyncio.run(flow._validate("user", "secret"))  # noqa: SLF001

    return validate, created, parser


def test_session_is_released_after_a_successful_check(flow_env):
    validate, created, _parser = flow_env
    assert validate() == {}
    [(session, kwargs)] = created
    assert kwargs.get("auto_cleanup") is False  # no shutdown listener left behind per check
    assert session.detached == 1


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        ("FddbAuthError", "invalid_auth"),
        ("FddbConnectionError", "cannot_connect"),
        ("FddbParseError", "unexpected_page"),
    ],
)
def test_session_is_released_after_a_failed_check(flow_env, error, expected):
    validate, created, parser = flow_env
    assert validate(getattr(parser, error)("x")) == {"base": expected}
    [(session, _kwargs)] = created
    assert session.detached == 1
