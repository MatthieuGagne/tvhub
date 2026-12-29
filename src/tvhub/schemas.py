"""HTTP response models: the one place a database row becomes what the phone receives.

Row-backed models convert with from_row, which reads exactly the model's fields, so a new
column changes no response until a model declares it, and SQLite 0/1 becomes bool.
"""

from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict


class Schema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    @classmethod
    def from_row(cls, row: Any) -> Self:
        return cls.model_validate({name: row[name] for name in cls.model_fields})


class Page[T](Schema):
    items: list[T]
    has_more: bool
    next: str | None
    total: int | None


class MyEntry(Schema):
    watched_date: str
    rating: float | None
    liked: bool
    review_text: str | None


class LogResult(Schema):
    diary_entry_id: int
    lb_sync_state: Literal["pending", "syncing", "synced", "failed", "dirty", "deleted"]


class DiaryEntry(Schema):
    id: int
    film_id: int
    watched_date: str
    rating: float | None
    liked: bool
    rewatch: bool
    review_text: str | None
    tags: str | None
    origin: str
    lb_sync_state: str
    lb_error: str | None
    title: str
    year: int | None
    letterboxd_slug: str | None
    poster_url: str | None


class DiaryPage(Page[DiaryEntry]):
    pass


class DiaryDeleted(Schema):
    deleted: int
