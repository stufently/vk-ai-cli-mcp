from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from html import unescape
from urllib.parse import parse_qs, urljoin, urlparse

import requests
from bs4 import BeautifulSoup, Tag

from vk_ai.exceptions import (
    ActionNotAvailableError,
    AuthenticationError,
    OutcomeUnknownError,
    SessionDataError,
)
from vk_ai.web.client import VKWebClient

PEER_RE = re.compile(r"(?:peer|sel|id)=(-?\d+)")
USER_PATH_RE = re.compile(r"/(?:id)?(\d+)(?:\?|$)")
SPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class MobileForm:
    action: str
    method: str
    fields: dict[str, str]
    text_fields: frozenset[str]


@dataclass(frozen=True, slots=True)
class MobileLink:
    href: str
    text: str


def normalized_text(value: str) -> str:
    return SPACE_RE.sub(" ", unescape(value)).strip()


def page_text(html: str) -> str:
    return normalized_text(BeautifulSoup(html, "html.parser").get_text(" "))


def parse_forms(html: str, base_url: str) -> list[MobileForm]:
    soup = BeautifulSoup(html, "html.parser")
    forms: list[MobileForm] = []
    for node in soup.find_all("form"):
        if not isinstance(node, Tag):
            continue
        fields: dict[str, str] = {}
        text_fields: set[str] = set()
        for control in node.find_all(["input", "textarea", "select"]):
            if not isinstance(control, Tag):
                continue
            name = control.get("name")
            if not isinstance(name, str) or not name:
                continue
            value = control.get("value", "")
            fields[name] = value if isinstance(value, str) else ""
            if control.name == "textarea" or control.get("type") in {"text", "search"}:
                text_fields.add(name)
        action = node.get("action") or base_url
        method = str(node.get("method") or "GET").upper()
        forms.append(
            MobileForm(
                action=urljoin(base_url, str(action)),
                method=method,
                fields=fields,
                text_fields=frozenset(text_fields),
            )
        )
    return forms


def parse_links(html: str, base_url: str) -> list[MobileLink]:
    soup = BeautifulSoup(html, "html.parser")
    links: list[MobileLink] = []
    for node in soup.find_all("a", href=True):
        if not isinstance(node, Tag):
            continue
        href = node.get("href")
        if isinstance(href, str):
            links.append(
                MobileLink(
                    href=urljoin(base_url, href),
                    text=normalized_text(node.get_text(" ")),
                )
            )
    return links


def response_url(response: requests.Response, fallback: str) -> str:
    return response.url or fallback


def ensure_web_page(response: requests.Response) -> None:
    if response.status_code >= 400:
        raise SessionDataError(f"VK web action failed with HTTP {response.status_code}.")
    path = urlparse(response.url or "").path.casefold()
    if path.startswith("/login") or path.startswith("/challenge"):
        raise AuthenticationError("The saved VK web session requires sign-in or verification.")


def choose_form(
    forms: Iterable[MobileForm],
    *,
    field_names: Iterable[str],
    action_markers: Iterable[str],
) -> tuple[MobileForm, str]:
    wanted = tuple(item.casefold() for item in field_names)
    markers = tuple(item.casefold() for item in action_markers)
    for form in forms:
        candidate = next((name for name in wanted if name in form.fields), None)
        if candidate and any(marker in form.action.casefold() for marker in markers):
            return form, candidate
    raise ActionNotAvailableError("VK did not offer the requested action on this page.")


def choose_link(
    links: Iterable[MobileLink],
    *,
    text_markers: Iterable[str],
    href_markers: Iterable[str] = (),
    target_id: int | None = None,
) -> MobileLink:
    texts = tuple(item.casefold() for item in text_markers)
    hrefs = tuple(item.casefold() for item in href_markers)
    for link in links:
        haystack = link.text.casefold()
        href = link.href.casefold()
        if not any(marker in haystack for marker in texts):
            continue
        if hrefs and not any(marker in href for marker in hrefs):
            continue
        if target_id is not None and str(target_id) not in href:
            continue
        return link
    raise ActionNotAvailableError("VK did not offer the requested action on this page.")


class MobileVKActions:
    """Typed adapters over VK's mobile HTML forms; no raw endpoint is exposed."""

    def __init__(self, client: VKWebClient, *, base_url: str = "https://m.vk.com/") -> None:
        self.client = client
        self.base_url = base_url

    def _get(self, path: str) -> requests.Response:
        try:
            response = self.client.request("GET", urljoin(self.base_url, path))
        except requests.RequestException as exc:
            raise SessionDataError("VK web page could not be read.") from exc
        ensure_web_page(response)
        return response

    def _submit(self, form: MobileForm, fields: Mapping[str, str]) -> requests.Response:
        try:
            if form.method == "GET":
                response = self.client.request("GET", form.action, params=fields)
            else:
                response = self.client.request("POST", form.action, data=fields)
        except requests.RequestException as exc:
            raise OutcomeUnknownError(
                "VK write request failed after submission; the outcome is unknown."
            ) from exc
        ensure_web_page(response)
        return response

    def _follow(self, link: MobileLink) -> requests.Response:
        try:
            response = self.client.request("GET", link.href)
        except requests.RequestException as exc:
            raise OutcomeUnknownError(
                "VK write request failed after submission; the outcome is unknown."
            ) from exc
        ensure_web_page(response)
        return response

    def conversations(self, limit: int) -> list[tuple[int, str, str]]:
        response = self._get("/mail")
        records: list[tuple[int, str, str]] = []
        seen: set[int] = set()
        for link in parse_links(response.text, response_url(response, self.base_url)):
            parsed = urlparse(link.href)
            if "/mail" not in parsed.path:
                continue
            query = parse_qs(parsed.query)
            peer_values = query.get("peer") or query.get("sel")
            if not peer_values:
                continue
            raw_peer = peer_values[0]
            if not raw_peer.lstrip("-").isdigit():
                continue
            peer_id = int(raw_peer)
            if peer_id in seen:
                continue
            seen.add(peer_id)
            records.append((peer_id, link.text or str(peer_id), ""))
            if len(records) == limit:
                break
        return records

    def message_history(self, peer_id: int, limit: int) -> list[str]:
        response = self._get(f"/mail?act=show&peer={peer_id}")
        soup = BeautifulSoup(response.text, "html.parser")
        values: list[str] = []
        selectors = (
            "[class*='mail__message']",
            "[class*='mi_text']",
            "[class*='message__text']",
            "[data-cmid]",
        )
        for selector in selectors:
            for node in soup.select(selector):
                text = normalized_text(node.get_text(" "))
                if text and text not in values:
                    values.append(text)
            if values:
                break
        return values[-limit:]

    def send_message(self, peer_id: int, message: str) -> None:
        page = self._get(f"/mail?act=show&peer={peer_id}")
        base = response_url(page, self.base_url)
        form, field = choose_form(
            parse_forms(page.text, base),
            field_names=("message", "msg"),
            action_markers=("/mail", "al_im.php"),
        )
        fields = dict(form.fields)
        fields[field] = message
        fields.setdefault("to", str(peer_id))
        sent = self._submit(form, fields)
        if normalized_text(message) in page_text(sent.text):
            return
        check = self._get(f"/mail?act=show&peer={peer_id}")
        if normalized_text(message) not in page_text(check.text):
            raise OutcomeUnknownError(
                "VK accepted the message request, but delivery could not be verified."
            )

    def wall_post(self, owner_id: int, message: str) -> None:
        page = self._get(f"/id{owner_id}")
        base = response_url(page, self.base_url)
        form, field = choose_form(
            parse_forms(page.text, base),
            field_names=("message", "text"),
            action_markers=("wall", "id"),
        )
        fields = dict(form.fields)
        fields[field] = message
        posted = self._submit(form, fields)
        if normalized_text(message) in page_text(posted.text):
            return
        check = self._get(f"/id{owner_id}")
        if normalized_text(message) not in page_text(check.text):
            raise OutcomeUnknownError(
                "VK accepted the wall post request, but the new post could not be verified."
            )

    def wall_posts(self, owner_id: int, limit: int) -> list[tuple[int, str]]:
        page = self._get(f"/id{owner_id}")
        soup = BeautifulSoup(page.text, "html.parser")
        records: list[tuple[int, str]] = []
        seen: set[int] = set()

        def post_container(item: Tag) -> bool:
            classes = item.get("class")
            if not isinstance(classes, list):
                return False
            class_text = " ".join(str(value) for value in classes).casefold()
            return any(marker in class_text for marker in ("wall_item", "post", "wall__item"))

        for link in soup.find_all("a", href=True):
            if not isinstance(link, Tag):
                continue
            href = str(link.get("href") or "")
            match = re.search(rf"/wall{owner_id}_(\d+)", href)
            if not match:
                continue
            post_id = int(match.group(1))
            if post_id in seen:
                continue
            seen.add(post_id)
            container = link.find_parent(post_container)
            text = normalized_text((container or link).get_text(" "))
            records.append((post_id, text))
            if len(records) == limit:
                break
        return records

    def wall_delete(self, owner_id: int, post_id: int) -> None:
        page = self._get(f"/wall{owner_id}_{post_id}")
        base = response_url(page, self.base_url)
        link = choose_link(
            parse_links(page.text, base),
            text_markers=("delete", "удалить"),
            href_markers=("delete", "del"),
        )
        self._follow(link)
        check = self._get(f"/wall{owner_id}_{post_id}")
        if "wall_deleted" not in check.url and not any(
            marker in page_text(check.text).casefold()
            for marker in ("post deleted", "запись удалена", "post not found", "запись не найдена")
        ):
            raise OutcomeUnknownError(
                "VK accepted the delete request, but deletion could not be verified."
            )

    def set_reaction(self, owner_id: int, post_id: int, liked: bool) -> bool:
        path = f"/wall{owner_id}_{post_id}"
        page = self._get(path)
        base = response_url(page, self.base_url)
        links = parse_links(page.text, base)
        states = [(link, self._reaction_target_state(link)) for link in links]
        if any(state is not None and state != liked for _, state in states):
            return False
        link = next((item for item, state in states if state == liked), None)
        if link is None:
            raise ActionNotAvailableError("VK did not offer a reaction action on this page.")
        self._follow(link)
        check = self._get(path)
        check_states = [
            self._reaction_target_state(item)
            for item in parse_links(check.text, response_url(check, self.base_url))
        ]
        if not any(state is not None and state != liked for state in check_states):
            raise OutcomeUnknownError(
                "VK accepted the reaction request, but the new state could not be verified."
            )
        return True

    def reaction_state(self, owner_id: int, post_id: int) -> bool:
        page = self._get(f"/wall{owner_id}_{post_id}")
        states = [
            self._reaction_target_state(item)
            for item in parse_links(page.text, response_url(page, self.base_url))
        ]
        if False in states:
            return True
        if True in states:
            return False
        raise ActionNotAvailableError("VK did not expose reaction state for this post.")

    @staticmethod
    def _reaction_target_state(link: MobileLink) -> bool | None:
        text = link.text.casefold()
        href = link.href.casefold()
        if not any(marker in href for marker in ("like", "reaction")):
            return None
        query = parse_qs(urlparse(link.href).query)
        action = " ".join(query.get("act", [])).casefold()
        if "unlike" in action or any(
            marker in text for marker in ("unlike", "не нравится", "убрать отметку")
        ):
            return False
        if "like" in action or any(marker in text for marker in ("like", "нравится")):
            return True
        return None

    def friend_requests(self, limit: int) -> list[tuple[int, str]]:
        response = self._get("/friends?section=requests")
        records: list[tuple[int, str]] = []
        seen: set[int] = set()
        for link in parse_links(response.text, response_url(response, self.base_url)):
            match = USER_PATH_RE.search(urlparse(link.href).path)
            if not match or not link.text:
                continue
            user_id = int(match.group(1))
            if user_id in seen:
                continue
            seen.add(user_id)
            records.append((user_id, link.text))
            if len(records) == limit:
                break
        return records

    def respond_friend(self, user_id: int, accept: bool) -> None:
        path = "/friends?section=requests"
        page = self._get(path)
        base = response_url(page, self.base_url)
        markers = (
            ("accept", "add friend", "добавить", "принять")
            if accept
            else (
                "decline",
                "reject",
                "отклонить",
            )
        )
        link = choose_link(
            parse_links(page.text, base),
            text_markers=markers,
            href_markers=("friend", "add", "del", "remove"),
            target_id=user_id,
        )
        self._follow(link)
        check = self._get(path)
        try:
            choose_link(
                parse_links(check.text, response_url(check, self.base_url)),
                text_markers=markers,
                href_markers=("friend", "add", "del", "remove"),
                target_id=user_id,
            )
        except ActionNotAvailableError:
            return
        raise OutcomeUnknownError(
            "VK accepted the friend request response, but the new state could not be verified."
        )

    def group_summary(self, group: str) -> tuple[str, bool]:
        page = self._get(f"/{group}")
        soup = BeautifulSoup(page.text, "html.parser")
        title = normalized_text(soup.title.get_text(" ") if soup.title else group)
        links = parse_links(page.text, response_url(page, self.base_url))
        is_member = any(
            marker in link.text.casefold()
            for link in links
            for marker in ("leave group", "unsubscribe", "выйти", "отписаться")
        )
        return title, is_member

    def set_group_membership(self, group: str, joined: bool) -> bool:
        path = f"/{group}"
        page = self._get(path)
        base = response_url(page, self.base_url)
        join_text = ("join", "subscribe", "вступить", "подписаться")
        leave_text = ("leave", "unsubscribe", "выйти", "отписаться")
        desired = join_text if joined else leave_text
        opposite = leave_text if joined else join_text
        links = parse_links(page.text, base)
        try:
            link = choose_link(
                links,
                text_markers=desired,
                href_markers=("group", "enter", "leave", "subscribe"),
            )
        except ActionNotAvailableError:
            choose_link(
                links,
                text_markers=opposite,
                href_markers=("group", "enter", "leave", "subscribe"),
            )
            return False
        self._follow(link)
        check = self._get(path)
        choose_link(
            parse_links(check.text, response_url(check, self.base_url)),
            text_markers=opposite,
            href_markers=("group", "enter", "leave", "subscribe"),
        )
        return True
