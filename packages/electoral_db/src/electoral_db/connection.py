"""Backward-compatible imports for the shared session infrastructure.

New code may import electoral_db.session; both paths expose identical objects.
"""

from .session import DatabaseRuntime, DatabaseSettings, create_runtime, sqlalchemy_async_url

__all__ = ["DatabaseRuntime", "DatabaseSettings", "create_runtime", "sqlalchemy_async_url"]
