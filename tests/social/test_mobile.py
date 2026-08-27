from __future__ import annotations

from typing import Any

import pytest
import requests

from vk_ai.exceptions import AuthenticationError, OutcomeUnknownError, SessionDataError
from vk_ai.social.mobile import MobileVKActions, ensure_web_page, parse_forms


def response(text: str, url: str = "https://m.vk.com/mail") -> requests.Response:
    value = requests.Response()
    value.status_code = 200
    value.url = url
    value._content = text.encode()
    value.encoding = "utf-8"
    return value


class FakeClient:
    def __init__(self, responses: list[requests.Response]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def request(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        self.calls.append((method, path, kwargs))
        return self.responses.pop(0)


def test_parse_forms_keeps_hidden_csrf_fields_and_resolves_action() -> None:
    forms = parse_forms(
        '<form method="post" action="/mail?act=send">'
        '<input type="hidden" name="hash" value="safe-hash">'
        '<textarea name="message"></textarea></form>',
        "https://m.vk.com/mail?act=show&peer=42",
    )

    assert forms[0].action == "https://m.vk.com/mail?act=send"
    assert forms[0].method == "POST"
    assert forms[0].fields == {"hash": "safe-hash", "message": ""}


def test_send_message_submits_discovered_form_and_verifies_response() -> None:
    client = FakeClient(
        [
            response(
                '<form method="post" action="/mail?act=send">'
                '<input type="hidden" name="hash" value="csrf">'
                '<textarea name="message"></textarea></form>',
                "https://m.vk.com/mail?act=show&peer=42",
            ),
            response("<div class='mail__message'>hello</div>"),
        ]
    )

    MobileVKActions(client).send_message(42, "hello")  # type: ignore[arg-type]

    method, path, kwargs = client.calls[1]
    assert (method, path) == ("POST", "https://m.vk.com/mail?act=send")
    assert kwargs["data"] == {"hash": "csrf", "message": "hello", "to": "42"}


def test_send_message_reports_unknown_outcome_instead_of_retrying_write() -> None:
    client = FakeClient(
        [
            response(
                '<form method="post" action="/mail?act=send">'
                '<textarea name="message"></textarea></form>'
            ),
            response("accepted"),
            response("conversation without the new text"),
        ]
    )

    with pytest.raises(OutcomeUnknownError, match="could not be verified"):
        MobileVKActions(client).send_message(42, "hello")  # type: ignore[arg-type]

    assert [call[0] for call in client.calls] == ["GET", "POST", "GET"]


def test_like_is_idempotent_when_page_already_offers_unlike() -> None:
    client = FakeClient(
        [
            response(
                '<a href="/like?act=unlike&wall=1_2">Unlike</a>',
                "https://m.vk.com/wall1_2",
            )
        ]
    )

    changed = MobileVKActions(client).set_reaction(1, 2, True)  # type: ignore[arg-type]

    assert changed is False
    assert len(client.calls) == 1


def test_group_membership_follows_discovered_csrf_link_and_checks_state() -> None:
    client = FakeClient(
        [
            response(
                '<a href="/groups?act=enter&gid=1&hash=x">Join group</a>',
                "https://m.vk.com/club1",
            ),
            response("ok", "https://m.vk.com/groups?act=enter&gid=1&hash=x"),
            response(
                '<a href="/groups?act=leave&gid=1&hash=y">Leave group</a>',
                "https://m.vk.com/club1",
            ),
        ]
    )

    changed = MobileVKActions(client).set_group_membership("club1", True)  # type: ignore[arg-type]

    assert changed is True
    assert client.calls[1][:2] == (
        "GET",
        "https://m.vk.com/groups?act=enter&gid=1&hash=x",
    )


def test_read_adapters_extract_conversations_history_wall_friends_and_group() -> None:
    client = FakeClient(
        [
            response(
                '<a href="/mail?act=show&peer=42">Alice</a>'
                '<a href="/mail?act=show&peer=42">duplicate</a>'
            ),
            response(
                '<div class="mail__message">first</div><div class="mail__message">second</div>'
            ),
            response(
                '<div class="wall_item"><p>post text</p><a href="/wall777_9">open</a></div>',
                "https://m.vk.com/id777",
            ),
            response(
                '<a href="/id100">Alice</a><a href="/id100">duplicate</a>',
                "https://m.vk.com/friends?section=requests",
            ),
            response(
                '<title>Example group</title><a href="/groups?act=leave&gid=1">Leave group</a>',
                "https://m.vk.com/club1",
            ),
        ]
    )
    actions = MobileVKActions(client)  # type: ignore[arg-type]

    assert actions.conversations(10) == [(42, "Alice", "")]
    assert actions.message_history(42, 1) == ["second"]
    assert actions.wall_posts(777, 10) == [(9, "post text open")]
    assert actions.friend_requests(10) == [(100, "Alice")]
    assert actions.group_summary("club1") == ("Example group", True)


def test_wall_post_and_delete_use_page_contracts_and_postconditions() -> None:
    client = FakeClient(
        [
            response(
                '<form method="post" action="/wall?act=post">'
                '<input name="hash" value="csrf"><textarea name="message"></textarea></form>',
                "https://m.vk.com/id777",
            ),
            response("<div>new post</div>"),
            response(
                '<a href="/wall?act=delete&post=777_9&hash=x">Delete</a>',
                "https://m.vk.com/wall777_9",
            ),
            response("ok", "https://m.vk.com/wall?act=delete&post=777_9&hash=x"),
            response("Запись удалена", "https://m.vk.com/wall777_9"),
        ]
    )
    actions = MobileVKActions(client)  # type: ignore[arg-type]

    actions.wall_post(777, "new post")
    actions.wall_delete(777, 9)

    assert client.calls[1][2]["data"]["hash"] == "csrf"
    assert client.calls[3][0] == "GET"


def test_reaction_state_is_derived_from_the_action_vk_offers() -> None:
    client = FakeClient(
        [
            response('<a href="/like?act=unlike&wall=1_2">Unlike</a>'),
            response('<a href="/like?act=like&wall=1_3">Like</a>'),
        ]
    )
    actions = MobileVKActions(client)  # type: ignore[arg-type]

    assert actions.reaction_state(1, 2) is True
    assert actions.reaction_state(1, 3) is False


def test_friend_response_checks_that_the_request_action_disappeared() -> None:
    client = FakeClient(
        [
            response(
                '<a href="/friends?act=add&id=100&hash=x">Accept</a>',
                "https://m.vk.com/friends?section=requests",
            ),
            response("ok", "https://m.vk.com/friends?act=add&id=100&hash=x"),
            response("No requests", "https://m.vk.com/friends?section=requests"),
        ]
    )

    MobileVKActions(client).respond_friend(100, True)  # type: ignore[arg-type]

    assert len(client.calls) == 3


def test_web_page_guard_rejects_http_errors_and_auth_redirects() -> None:
    bad = response("error")
    bad.status_code = 503
    with pytest.raises(SessionDataError, match="HTTP 503"):
        ensure_web_page(bad)

    login = response("login", "https://m.vk.com/login")
    with pytest.raises(AuthenticationError, match="requires sign-in"):
        ensure_web_page(login)
