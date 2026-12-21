"""FddbClient.login: only a rejected login is an authentication error, a server error is not."""

from __future__ import annotations

import asyncio
from http.cookies import SimpleCookie

from conftest import api, const, parser
import pytest


class FakeResponse:
    def __init__(self, status, cookie):
        self.status = status
        self.cookies = SimpleCookie({const.SESSION_COOKIE: cookie} if cookie else {})

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False


class FakeSession:
    def __init__(self, status, cookie=None):
        self._response = FakeResponse(status, cookie)

    def post(self, *_args, **_kwargs):
        return self._response


def _login(status, cookie=None):
    client = api.FddbClient(FakeSession(status, cookie), "user", "secret")
    asyncio.run(client.login())
    return client._cookie  # noqa: SLF001


@pytest.mark.parametrize("status", [500, 503])
def test_server_error_while_logging_in_is_a_connection_error(status):
    with pytest.raises(parser.FddbConnectionError, match=f"HTTP {status}"):
        _login(status)


@pytest.mark.parametrize("status", [200, 302, 403])
def test_login_without_a_session_cookie_is_an_auth_error(status):
    with pytest.raises(parser.FddbAuthError):
        _login(status)


@pytest.mark.parametrize("status", [302, 503])
def test_a_session_cookie_is_a_login_whatever_the_status(status):
    assert _login(status, "cookie") == "cookie"
