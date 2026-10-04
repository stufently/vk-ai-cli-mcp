from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from html import unescape
from urllib.parse import parse_qs, unquote, urljoin, urlparse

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
GROUP_JOIN_TEXT = ("join", "subscribe", "вступить", "подписаться")
GROUP_LEAVE_TEXT = ("leave", "unsubscribe", "выйти", "отписаться")
GROUP_HREF_MARKERS = ("group", "enter", "leave", "subscribe")
COMMENT_LINK_MARKERS = ("reply", "comment", "cid=")
NOT_A_POST_FORM = ("search", "comment", "reply")
GROUP_ID_QUERY_KEYS = ("gid", "group_id")
NUMERIC_GROUP_RE = re.compile(r"(?:club|public|event)?(\d+)")
TARGET_QUERY_KEYS = ("id", "uid", "user_id", "mid")
NON_SUBMITTED_INPUTS = frozenset({"submit", "button", "image", "reset", "file"})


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


def visible_text(html: str, *, skip_form_field: str | None = None) -> str:
    """Rendered text without form controls, so a draft echoed back is not a result.

    With ``skip_form_field`` the whole composer form holding that field is dropped too,
    since a re-rendered composer may echo the draft outside its textarea.
    """
    soup = BeautifulSoup(html, "html.parser")
    if skip_form_field is not None:
        for form in soup.find_all("form"):
            if isinstance(form, Tag) and form.find(None, {"name": skip_form_field}):
                form.decompose()
    for node in soup.find_all(["textarea", "input", "select", "script", "style"]):
        node.decompose()
    return SPACE_RE.sub(" ", soup.get_text(" ")).strip()


def occurrences(html: str, message: str, *, composer_field: str | None = None) -> int:
    needle = SPACE_RE.sub(" ", message).strip()
    if not needle:
        return 0
    return visible_text(html, skip_form_field=composer_field).count(needle)


def has_marker(text: str, markers: Iterable[str]) -> bool:
    """Whole-word match: "subscribe" must not match the text "Unsubscribe"."""
    folded = text.casefold()
    return any(
        re.search(rf"(?<!\w){re.escape(marker.casefold())}(?!\w)", folded) for marker in markers
    )


def link_targets(href: str) -> set[int]:
    parsed = urlparse(href)
    targets: set[int] = set()
    match = USER_PATH_RE.search(parsed.path)
    if match:
        targets.add(int(match.group(1)))
    query = parse_qs(parsed.query)
    for key in TARGET_QUERY_KEYS:
        for value in query.get(key, []):
            if value.lstrip("-").isdigit():
                targets.add(int(value))
    return targets


def mentions_post(href: str, owner_id: int, post_id: int) -> bool:
    """A link acting on this post itself, not on one of its comments.

    Relative comment links on the post page resolve under ``/wall{owner}_{post}`` too,
    so the id alone does not tell them apart.
    """
    decoded = unquote(href)
    if any(marker in decoded.casefold() for marker in COMMENT_LINK_MARKERS):
        return False
    pattern = rf"(?<![\d-]){re.escape(f'{owner_id}_{post_id}')}(?!\d)"
    return re.search(pattern, decoded) is not None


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
            input_type = str(control.get("type") or "text").casefold()
            if control.name == "input" and input_type in NON_SUBMITTED_INPUTS:
                continue
            if input_type in {"checkbox", "radio"} and not control.has_attr("checked"):
                continue
            if control.name == "select":
                option = control.find("option", selected=True) or control.find("option")
                value = option.get("value", option.get_text()) if isinstance(option, Tag) else ""
            elif control.name == "textarea":
                value = control.get_text()
            else:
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
        href = link.href.casefold()
        if not has_marker(link.text, texts):
            continue
        if hrefs and not any(marker in href for marker in hrefs):
            continue
        if target_id is not None and target_id not in link_targets(link.href):
            continue
        return link
    raise ActionNotAvailableError("VK did not offer the requested action on this page.")


def group_ids(href: str) -> set[int]:
    query = parse_qs(urlparse(href).query)
    return {
        int(value)
        for key in GROUP_ID_QUERY_KEYS
        for value in query.get(key, [])
        if value.lstrip("-").isdigit()
    }


def group_link(links: Iterable[MobileLink], markers: Iterable[str], group: str) -> MobileLink:
    """The membership link of this group only, never one of a recommended community.

    A numeric group must match by id. For a screen name the id is unknown, so the
    candidates must all point at one group; several distinct ids are refused as ambiguous.
    """
    text_markers = tuple(markers)
    candidates = [
        link
        for link in links
        if has_marker(link.text, text_markers)
        and any(marker in link.href.casefold() for marker in GROUP_HREF_MARKERS)
        and "notif" not in link.href.casefold()
    ]
    numeric = NUMERIC_GROUP_RE.fullmatch(group)
    if numeric is not None:
        wanted = int(numeric.group(1))
        candidates = [link for link in candidates if wanted in group_ids(link.href)]
    elif len({frozenset(group_ids(link.href)) for link in candidates}) > 1:
        raise ActionNotAvailableError("VK offered membership actions for several communities.")
    if not candidates:
        raise ActionNotAvailableError("VK did not offer the requested action on this page.")
    return candidates[0]


class MobileVKActions:
    """Typed adapters over VK's mobile HTML forms; no raw endpoint is exposed."""

    def __init__(self, client: VKWebClient, *, base_url: str = "https://m.vk.ru/") -> None:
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
                # Nested matches would repeat the inner text; keep the innermost only.
                if node.select_one(selector) is not None:
                    continue
                text = normalized_text(node.get_text(" "))
                if text:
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
        before = occurrences(page.text, message, composer_field=field)
        sent = self._submit(form, fields)
        if occurrences(sent.text, message, composer_field=field) > before:
            return
        check = self._get(f"/mail?act=show&peer={peer_id}")
        if occurrences(check.text, message, composer_field=field) <= before:
            raise OutcomeUnknownError(
                "VK accepted the message request, but delivery could not be verified."
            )

    def wall_post(self, owner_id: int, message: str) -> None:
        page = self._get(f"/id{owner_id}")
        base = response_url(page, self.base_url)
        # Search and comment forms on the profile page carry "wall" and a text field too.
        forms = [
            form
            for form in parse_forms(page.text, base)
            if not any(marker in form.action.casefold() for marker in NOT_A_POST_FORM)
        ]
        form, field = choose_form(forms, field_names=("message", "text"), action_markers=("wall",))
        fields = dict(form.fields)
        fields[field] = message
        before = occurrences(page.text, message, composer_field=field)
        posted = self._submit(form, fields)
        if occurrences(posted.text, message, composer_field=field) > before:
            return
        check = self._get(f"/id{owner_id}")
        if occurrences(check.text, message, composer_field=field) <= before:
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
        links = [
            link
            for link in parse_links(page.text, base)
            if mentions_post(link.href, owner_id, post_id)
        ]
        link = choose_link(
            links, text_markers=("delete", "удалить"), href_markers=("delete", "del")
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
        links = self._post_links(page, owner_id, post_id)
        states = [(link, self._reaction_target_state(link)) for link in links]
        if any(state is not None and state != liked for _, state in states):
            return False
        link = next((item for item, state in states if state == liked), None)
        if link is None:
            raise ActionNotAvailableError("VK did not offer a reaction action on this page.")
        self._follow(link)
        check = self._get(path)
        check_states = [
            self._reaction_target_state(item) for item in self._post_links(check, owner_id, post_id)
        ]
        if not any(state is not None and state != liked for state in check_states):
            raise OutcomeUnknownError(
                "VK accepted the reaction request, but the new state could not be verified."
            )
        return True

    def reaction_state(self, owner_id: int, post_id: int) -> bool:
        page = self._get(f"/wall{owner_id}_{post_id}")
        states = [
            self._reaction_target_state(item) for item in self._post_links(page, owner_id, post_id)
        ]
        if False in states:
            return True
        if True in states:
            return False
        raise ActionNotAvailableError("VK did not expose reaction state for this post.")

    def _post_links(self, page: requests.Response, owner_id: int, post_id: int) -> list[MobileLink]:
        """Links of this post only; comment likes on the same page must not count."""
        return [
            link
            for link in parse_links(page.text, response_url(page, self.base_url))
            if mentions_post(link.href, owner_id, post_id)
        ]

    @staticmethod
    def _reaction_target_state(link: MobileLink) -> bool | None:
        text = link.text.casefold()
        href = link.href.casefold()
        if not any(marker in href for marker in ("like", "reaction")):
            return None
        query = parse_qs(urlparse(link.href).query)
        action = " ".join(query.get("act", [])).casefold()
        if action and "like" not in action and "reaction" not in action:
            # e.g. act=members: the "N people like this" list, not a reaction button.
            return None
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
        try:
            group_link(links, GROUP_LEAVE_TEXT, group)
        except ActionNotAvailableError:
            return title, False
        return title, True

    def set_group_membership(self, group: str, joined: bool) -> bool:
        path = f"/{group}"
        page = self._get(path)
        base = response_url(page, self.base_url)
        desired = GROUP_JOIN_TEXT if joined else GROUP_LEAVE_TEXT
        opposite = GROUP_LEAVE_TEXT if joined else GROUP_JOIN_TEXT
        links = parse_links(page.text, base)
        try:
            link = group_link(links, desired, group)
        except ActionNotAvailableError:
            group_link(links, opposite, group)
            return False
        self._follow(link)
        check = self._get(path)
        group_link(parse_links(check.text, response_url(check, self.base_url)), opposite, group)
        return True
