from __future__ import annotations

from typing import Any

import pytest
import requests

from vk_ai.exceptions import ActionNotAvailableError, OutcomeUnknownError, VKAIError
from vk_ai.social.mobile import MobileVKActions, parse_forms
from vk_ai.social.service import SocialService


def response(text: str, url: str = "https://m.vk.ru/") -> requests.Response:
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


def test_join_does_not_click_unsubscribe_on_a_followed_page() -> None:
    client = FakeClient(
        [response('<a href="/groups?act=leave&gid=1&hash=y">Unsubscribe</a>', "https://m.vk.ru/c")]
    )

    changed = MobileVKActions(client).set_group_membership("c", True)  # type: ignore[arg-type]

    assert changed is False
    assert len(client.calls) == 1


def test_group_summary_ignores_logout_link_without_group_markers() -> None:
    client = FakeClient(
        [response('<title>G</title><a href="/logout?hash=z">Выйти</a>', "https://m.vk.ru/c")]
    )

    _, is_member = MobileVKActions(client).group_summary("c")  # type: ignore[arg-type]

    assert is_member is False


def test_friend_response_matches_the_exact_user_id() -> None:
    client = FakeClient(
        [
            response(
                '<a href="/friends?act=add&id=512&hash=12">Accept</a>'
                '<a href="/friends?act=add&id=12&hash=x">Accept</a>',
                "https://m.vk.ru/friends?section=requests",
            ),
            response("ok"),
            response("No requests"),
        ]
    )

    MobileVKActions(client).respond_friend(12, True)  # type: ignore[arg-type]

    assert client.calls[1][1] == "https://m.vk.ru/friends?act=add&id=12&hash=x"


def test_comment_like_does_not_count_as_post_reaction() -> None:
    page = (
        '<a href="/like?act=unlike&object=wall_reply1_99">Unlike</a>'
        '<a href="/like?act=like&object=wall1_2&hash=h">Like</a>'
    )
    client = FakeClient(
        [
            response(page, "https://m.vk.ru/wall1_2"),
            response("ok"),
            response('<a href="/like?act=unlike&object=wall1_2">Unlike</a>'),
        ]
    )

    changed = MobileVKActions(client).set_reaction(1, 2, True)  # type: ignore[arg-type]

    assert changed is True
    assert client.calls[1][1] == "https://m.vk.ru/like?act=like&object=wall1_2&hash=h"


def test_reaction_ignores_posts_with_a_longer_id() -> None:
    client = FakeClient(
        [response('<a href="/like?act=unlike&object=wall11_23">Unlike</a>', "https://m.vk.ru/w")]
    )

    with pytest.raises(ActionNotAvailableError):
        MobileVKActions(client).reaction_state(1, 2)  # type: ignore[arg-type]


def test_wall_delete_never_follows_a_comment_delete_link() -> None:
    client = FakeClient(
        [
            response(
                '<a href="/wall?act=delete_comment&reply=777_55&hash=c">Delete</a>'
                '<a href="/wall?act=delete&post=777_9&hash=x">Delete</a>',
                "https://m.vk.ru/wall777_9",
            ),
            response("ok"),
            response("Запись удалена"),
        ]
    )

    MobileVKActions(client).wall_delete(777, 9)  # type: ignore[arg-type]

    assert client.calls[1][1] == "https://m.vk.ru/wall?act=delete&post=777_9&hash=x"


def test_form_serialization_follows_browser_rules() -> None:
    forms = parse_forms(
        '<form method="post" action="/wall?act=post">'
        '<input type="checkbox" name="friends_only" value="1">'
        '<input type="checkbox" name="signed" value="1" checked>'
        '<input type="radio" name="mode" value="a">'
        '<input type="radio" name="mode" value="b" checked>'
        '<input type="submit" name="cancel" value="Cancel">'
        '<select name="when"><option value="now">Now</option>'
        '<option value="later" selected>Later</option></select>'
        "<textarea name='message'>draft</textarea></form>",
        "https://m.vk.ru/id1",
    )

    assert forms[0].fields == {"signed": "1", "mode": "b", "when": "later", "message": "draft"}


def test_echoed_draft_is_not_a_delivered_message() -> None:
    form = '<form method="post" action="/mail?act=send"><textarea name="message"></textarea></form>'
    echoed = (
        '<form method="post" action="/mail?act=send">'
        '<textarea name="message">hello</textarea></form>'
    )
    client = FakeClient([response(form), response(echoed), response(echoed)])

    with pytest.raises(OutcomeUnknownError):
        MobileVKActions(client).send_message(42, "hello")  # type: ignore[arg-type]


def test_repeated_text_needs_a_new_occurrence() -> None:
    page = (
        "<div class='mail__message'>ok</div>"
        '<form method="post" action="/mail?act=send"><textarea name="message"></textarea></form>'
    )
    client = FakeClient([response(page), response(page), response(page)])

    with pytest.raises(OutcomeUnknownError):
        MobileVKActions(client).send_message(42, "ok")  # type: ignore[arg-type]


def test_history_keeps_repeats_and_skips_nested_duplicates() -> None:
    client = FakeClient(
        [
            response(
                "<div class='mail__message'><div class='mail__message_text'>ok</div></div>"
                "<div class='mail__message'><div class='mail__message_text'>ok</div></div>"
            )
        ]
    )

    assert MobileVKActions(client).message_history(42, 10) == ["ok", "ok"]  # type: ignore[arg-type]


@pytest.mark.parametrize("value", ["logout", "..", ".hidden", "Mail", "https://m.vk.ru/login"])
def test_group_rejects_session_pages_and_dot_names(value: str) -> None:
    with pytest.raises(VKAIError):
        SocialService._group(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("https://m.vk.ru/club1", "club1"), ("https://vk.com/durov_fans/", "durov_fans")],
)
def test_group_accepts_mobile_and_desktop_urls(value: str, expected: str) -> None:
    assert SocialService._group(value) == expected


def test_comment_links_under_the_post_url_are_never_followed() -> None:
    client = FakeClient(
        [
            response(
                '<a href="?act=delete_comment&reply=55&hash=c">Delete</a>'
                '<a href="/wall?act=delete&post=777_9&hash=x">Delete</a>',
                "https://m.vk.ru/wall777_9",
            ),
            response("ok"),
            response("Запись удалена"),
        ]
    )

    MobileVKActions(client).wall_delete(777, 9)  # type: ignore[arg-type]

    assert client.calls[1][1] == "https://m.vk.ru/wall?act=delete&post=777_9&hash=x"


def test_draft_preview_inside_the_composer_is_not_a_delivery() -> None:
    form = '<form method="post" action="/mail?act=send"><textarea name="message"></textarea></form>'
    echoed = (
        '<form method="post" action="/mail?act=send"><div class="preview">hello</div>'
        '<textarea name="message">hello</textarea></form>'
    )
    client = FakeClient([response(form), response(echoed), response(echoed)])

    with pytest.raises(OutcomeUnknownError):
        MobileVKActions(client).send_message(42, "hello")  # type: ignore[arg-type]


def test_join_ignores_a_recommended_community_button() -> None:
    client = FakeClient(
        [
            response(
                '<a href="/groups?act=enter&gid=99&hash=r">Вступить</a>'
                '<a href="/groups?act=enter&gid=1&hash=x">Вступить</a>',
                "https://m.vk.ru/club1",
            ),
            response("ok"),
            response('<a href="/groups?act=leave&gid=1&hash=y">Выйти из группы</a>'),
        ]
    )

    MobileVKActions(client).set_group_membership("club1", True)  # type: ignore[arg-type]

    assert client.calls[1][1] == "https://m.vk.ru/groups?act=enter&gid=1&hash=x"


def test_join_by_screen_name_refuses_ambiguous_communities() -> None:
    client = FakeClient(
        [
            response(
                '<a href="/groups?act=enter&gid=99&hash=r">Join</a>'
                '<a href="/groups?act=enter&gid=1&hash=x">Join</a>',
                "https://m.vk.ru/somegroup",
            )
        ]
    )

    with pytest.raises(ActionNotAvailableError):
        MobileVKActions(client).set_group_membership("somegroup", True)  # type: ignore[arg-type]

    assert len(client.calls) == 1


def test_notification_subscription_is_not_membership() -> None:
    client = FakeClient(
        [
            response(
                '<a href="/club1?act=subscribe_notif&gid=1">Подписаться</a>',
                "https://m.vk.ru/club1",
            )
        ]
    )

    with pytest.raises(ActionNotAvailableError):
        MobileVKActions(client).set_group_membership("club1", True)  # type: ignore[arg-type]


def test_likes_list_link_is_not_a_reaction_button() -> None:
    client = FakeClient(
        [
            response(
                '<a href="/like?act=members&object=wall1_2">5 people like this</a>'
                '<a href="/like?act=like&object=wall1_2&hash=h">Like</a>',
                "https://m.vk.ru/wall1_2",
            ),
            response("ok"),
            response('<a href="/like?act=unlike&object=wall1_2">Unlike</a>'),
        ]
    )

    MobileVKActions(client).set_reaction(1, 2, True)  # type: ignore[arg-type]

    assert client.calls[1][1] == "https://m.vk.ru/like?act=like&object=wall1_2&hash=h"


def test_wall_post_skips_search_and_comment_forms() -> None:
    page = (
        '<form method="get" action="/wall777?act=search"><input type="text" name="text"></form>'
        '<form method="post" action="/wall777?act=post"><textarea name="message"></textarea></form>'
    )
    client = FakeClient([response(page, "https://m.vk.ru/id777"), response("<div>new post</div>")])

    MobileVKActions(client).wall_post(777, "new post")  # type: ignore[arg-type]

    assert client.calls[1][:2] == ("POST", "https://m.vk.ru/wall777?act=post")
