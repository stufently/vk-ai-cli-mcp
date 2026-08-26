from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AudioTrack(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    owner_id: int
    artist: str
    title: str
    duration: int = Field(ge=0)
    url: str | None = None
    track_covers: list[str] = Field(default_factory=list)

    @classmethod
    def from_web(cls, payload: dict[str, Any], *, include_url: bool) -> AudioTrack:
        track = cls.model_validate(payload)
        return track if include_url else track.model_copy(update={"url": None})


class AudioAlbum(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    owner_id: int
    title: str
    artist: str
    plays: int | None = None
    url: str | None = None

    @classmethod
    def from_web(cls, payload: dict[str, Any], *, include_url: bool) -> AudioAlbum:
        album = cls.model_validate(payload)
        return album if include_url else album.model_copy(update={"url": None})
