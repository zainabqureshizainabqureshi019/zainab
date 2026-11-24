"""Reusable pagination support for FastAPI list endpoints."""

from dataclasses import dataclass
from typing import Annotated

from fastapi import HTTPException, Query


@dataclass(frozen=True)
class Pagination:
    page: int
    page_size: int

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


def get_pagination(
    page: Annotated[int, Query(ge=1, description="One-based page number")] = 1,
    page_size: Annotated[
        int,
        Query(ge=1, le=100, description="Records per page"),
    ] = 50,
) -> Pagination:
    if page_size > 100:
        raise HTTPException(
            status_code=422,
            detail="page_size must not exceed 100",
        )

    offset = (page - 1) * page_size
    if page < 1 or page_size < 1:
        raise HTTPException(
            status_code=422,
            detail="Pagination values must be positive",
        )
    if offset > 2147483647:
        raise HTTPException(
            status_code=422,
            detail="Pagination offset exceeds PostgreSQL limits",
        )

    return Pagination(page=page, page_size=page_size)
