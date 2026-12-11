from __future__ import annotations

import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "packages/electoral_db/src"))
from backend.app.agent import execute_analytical_sql


class ReadOnlyExecutor:
    def __init__(self) -> None:
        self.statements: list[str] = []

    async def fetch_read_only(self, statement: str):
        self.statements.append(statement)
        return [{"total": 2}]


class AnalyticalSqlSecurityTests(unittest.IsolatedAsyncioTestCase):
    async def test_approved_select_uses_read_only_execution_and_default_limit(self):
        executor = ReadOnlyExecutor()
        result = await execute_analytical_sql(executor, "SELECT count(*) AS total FROM villages")
        self.assertEqual(result["rows"], [{"total": 2}])
        self.assertIn("LIMIT 25", executor.statements[0])

    async def test_result_limit_is_capped(self):
        executor = ReadOnlyExecutor()
        await execute_analytical_sql(executor, "SELECT village_id FROM villages LIMIT 9000")
        self.assertIn("LIMIT 250", executor.statements[0])

    async def test_contact_tables_are_outside_dynamic_sql_scope(self):
        executor = ReadOnlyExecutor()
        result = await execute_analytical_sql(executor, "SELECT phone FROM sampark_sutra")
        self.assertIn("outside the approved", result["error"])
        self.assertEqual(executor.statements, [])

    async def test_normalized_votes_remain_read_only_and_exclude_identity_data(self):
        executor = ReadOnlyExecutor()
        result = await execute_analytical_sql(
            executor,
            "SELECT ec.election_id, sum(bv.votes) FROM booth_votes bv "
            "JOIN election_candidates ec USING (election_candidate_id) "
            "GROUP BY ec.election_id",
        )
        self.assertEqual(result["row_count"], 1)
        self.assertIn("LIMIT 25", executor.statements[0])
        for table in ("call", "call_centre_user", "sampark_sutra_audit_log", "auth.users"):
            blocked = await execute_analytical_sql(executor, f"SELECT * FROM {table}")
            self.assertIn("error", blocked)
        self.assertEqual(len(executor.statements), 1)

    async def test_removed_ward_table_is_outside_analytical_scope(self):
        executor = ReadOnlyExecutor()
        result = await execute_analytical_sql(executor, "SELECT * FROM urban_wards")
        self.assertIn("outside the approved", result["error"])
        self.assertEqual(executor.statements, [])

    async def test_multiple_statements_and_unsafe_functions_are_rejected(self):
        executor = ReadOnlyExecutor()
        for query in (
            "SELECT 1 FROM villages; SELECT 2 FROM villages",
            "SELECT pg_sleep(10) FROM villages",
            "SELECT pg_catalog.pg_sleep(10) FROM villages",
            "SELECT * FROM information_schema.tables",
            "SELECT * INTO result FROM villages",
        ):
            with self.subTest(query=query):
                result = await execute_analytical_sql(executor, query)
                self.assertIn("error", result)
        self.assertEqual(executor.statements, [])

    async def test_cte_over_approved_data_is_accepted(self):
        executor = ReadOnlyExecutor()
        result = await execute_analytical_sql(
            executor,
            "WITH totals AS (SELECT ac_no, count(*) AS n FROM election_booths GROUP BY ac_no) "
            "SELECT ac_no, n FROM totals LIMIT 10",
        )
        self.assertEqual(result["row_count"], 1)
        self.assertEqual(len(executor.statements), 1)

    async def test_join_using_clause_is_accepted_as_sql_syntax(self):
        executor = ReadOnlyExecutor()
        result = await execute_analytical_sql(
            executor,
            "SELECT e.election_year FROM election_booths eb "
            "JOIN elections e USING (election_id)",
        )
        self.assertEqual(result["row_count"], 1)
        self.assertIn("USING (election_id)", executor.statements[0])


if __name__ == "__main__":
    unittest.main()
