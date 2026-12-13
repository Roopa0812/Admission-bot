"""Tenant isolation helpers.

Always go through `tenant_select` for tenant-owned tables so a forgotten
`WHERE tenant_id = ...` cannot leak one institution's data to another.
"""

import uuid
from typing import TypeVar

from sqlalchemy import Select, select

T = TypeVar("T")


def tenant_select(model: type[T], tenant_id: uuid.UUID) -> Select:
    if not hasattr(model, "tenant_id"):
        raise TypeError(f"{model.__name__} is not a tenant-owned table")
    return select(model).where(model.tenant_id == tenant_id)  # type: ignore[attr-defined]
