from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ActionPreview(BaseModel):
    profile: str
    action: str
    target: str
    confirmed: Literal[False] = False


class ActionResult(BaseModel):
    profile: str
    action: str
    target: str
    changed: bool
    confirmed: Literal[True] = True


class Conversation(BaseModel):
    peer_id: int
    title: str
    preview: str = ""


class MessageHistory(BaseModel):
    peer_id: int
    text: list[str] = Field(default_factory=list)


class WallPost(BaseModel):
    owner_id: int
    post_id: int
    text: str = ""


class ReactionState(BaseModel):
    owner_id: int
    post_id: int
    liked: bool


class FriendRequest(BaseModel):
    user_id: int
    name: str


class GroupSummary(BaseModel):
    group: str
    title: str
    is_member: bool
