"""Re-export canonical identity helpers from electoral_db."""
from __future__ import annotations

from electoral_db.polling_identity_identity import (  # noqa: F401
    ACTIVE_STATUSES,
    correction_identity,
    entity_tuple,
    proposed_after_value,
    proposed_before_value,
    _norm,
)

TERMINAL_HISTORY_STATUSES = frozenset({"rejected", "applied", "rolled_back", "superseded"})