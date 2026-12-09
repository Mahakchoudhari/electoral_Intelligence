"""Legacy domain namespace retained; Better NF has no locality base tables.

Source locality and verification history remains in reference artifacts. No
phantom writable tables are registered in the authoritative Better NF metadata.
"""

from .base import Base

__all__ = []
