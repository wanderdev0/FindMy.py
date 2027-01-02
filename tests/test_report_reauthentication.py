# Test doubles stand in for the HTTP session and the login steps, which the checks would flag.
# pyright: reportArgumentType=false, reportAttributeAccessIssue=false, reportPrivateUsage=false
"""
Tests for a report fetch that Apple answers with 401 while the account holds a password.

The account signs in again and repeats the request. The repeat has to carry the token that
sign-in returned: with the old one Apple refuses it too, and a working sign-in looks failed.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from findmy.errors import UnauthorizedError
from findmy.reports import AsyncAppleAccount, LoginState, RemoteAnisetteProvider
from findmy.util.http import HttpResponse

NO_REPORTS = json.dumps({"acsnLocations": {"statusCode": "200", "locationPayload": []}}).encode()


def logged_in_with(dsid: str, token: str) -> dict[str, Any]:
    """Build the login state of an account holding this report token."""
    return {"dsid": dsid, "mobileme_data": {"tokens": {"searchPartyToken": token}}}


class Apple:
    """Accepts one token for report fetches, and records which ones it was sent."""

    def __init__(self, accepts: str) -> None:
        self._accepts = accepts
        self.auths: list[tuple[str, str]] = []

    async def post(self, _url: str, *, auth: tuple[str, str], **_: object) -> HttpResponse:
        self.auths.append(auth)
        if auth[1] == self._accepts:
            return HttpResponse(200, NO_REPORTS)
        return HttpResponse(401, b"")

    async def close(self) -> None:
        pass


def an_account(monkeypatch: pytest.MonkeyPatch, apple: Apple) -> AsyncAppleAccount:
    """Build an account with an expired token, whose next sign-in returns a new one."""
    account = AsyncAppleAccount(RemoteAnisetteProvider("https://example.invalid"))
    account._username, account._password = "someone@example.com", "password"
    account._login_state = LoginState.LOGGED_IN
    account._login_state_data = logged_in_with("old-dsid", "old-token")

    async def headers(*_: object, **__: object) -> dict[str, str]:
        return {}

    async def authenticate(*_: object, **__: object) -> LoginState:
        account._login_state = LoginState.AUTHENTICATED
        return account._login_state

    async def login_mobileme() -> LoginState:
        account._login_state = LoginState.LOGGED_IN
        account._login_state_data = logged_in_with("new-dsid", "new-token")
        return account._login_state

    monkeypatch.setattr(account, "_http", apple)
    monkeypatch.setattr(account, "get_anisette_headers", headers)
    monkeypatch.setattr(account, "_gsa_authenticate", authenticate)
    monkeypatch.setattr(account, "_login_mobileme", login_mobileme)
    return account


@pytest.mark.asyncio
async def test_the_repeated_request_carries_the_new_token(monkeypatch: pytest.MonkeyPatch) -> None:
    apple = Apple(accepts="new-token")
    account = an_account(monkeypatch, apple)

    assert await account.fetch_raw_reports([(["key"], [])]) == []
    assert apple.auths == [("old-dsid", "old-token"), ("new-dsid", "new-token")]


@pytest.mark.asyncio
async def test_a_new_token_that_is_refused_too_is_not_tried_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    apple = Apple(accepts="neither")
    account = an_account(monkeypatch, apple)

    with pytest.raises(UnauthorizedError):
        await account.fetch_raw_reports([(["key"], [])])
    assert len(apple.auths) == 2
