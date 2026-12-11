"""Destination routing — DRY RUN ONLY.

`plan()` records where a file WOULD go. There is deliberately no function here that copies, moves
or deletes anything: live routing is not implemented and is not authorized (GNU-DES-001). Enabling
it will be a reviewed code change plus an explicit approval, not a flag.
"""
from __future__ import annotations

from dataclasses import dataclass

from .classify import Classification


class LiveRoutingNotAuthorized(Exception):
    pass


@dataclass(frozen=True)
class Plan:
    mode: str
    path: str
    action: str


def plan(c: Classification) -> Plan:
    return Plan(mode="dry-run", path=c.planned_dest, action="none — original stays where it is; no copy, move or delete is performed")


def apply(*_a, **_k):  # pragma: no cover - exists so callers get a clear refusal
    raise LiveRoutingNotAuthorized("Live routing is not implemented or authorized. Dry-run planning only.")
