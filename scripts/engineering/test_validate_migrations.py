"""Unit tests for the migration validation script."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from validate_migrations import ROOT, find_startup_ddl


class TestStartupDdlGuard(unittest.TestCase):
    def test_finds_schema_ddl_in_startup_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "main.py"
            source.write_text('async def lifespan():\n    await conn.execute("ALTER TABLE public.sample ADD COLUMN x int")\n')
            self.assertEqual(find_startup_ddl([source]), [str(source)])

    def test_allows_connection_only_startup_sources(self) -> None:
        paths = [ROOT / "backend/app/main.py", ROOT / "caller-service/app/main.py"]
        self.assertEqual(find_startup_ddl(paths), [])


if __name__ == "__main__":
    unittest.main()
