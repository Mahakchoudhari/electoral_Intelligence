import asyncio
import unittest

from electoral_db.query import SQLAlchemyExecutor, execute_sql, fetch_all, fetch_one, fetch_value


class _Record(dict):
    def __getitem__(self, key):
        if isinstance(key, int):
            return tuple(self.values())[key]
        return super().__getitem__(key)


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows

    def first(self):
        return self._rows[0] if self._rows else None


class _Connection:
    def __init__(self):
        self.calls = []

    async def exec_driver_sql(self, statement, parameters=()):
        self.calls.append((statement, parameters))
        return _Result([_Record(value=7)])


class _Session:
    def __init__(self):
        self.raw_connection = _Connection()
        self.statements = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    def begin(self):
        return self

    async def execute(self, statement):
        self.statements.append(str(statement))

    async def connection(self):
        return self.raw_connection


class SqlAlchemyRawQueryTests(unittest.TestCase):
    def test_native_positional_binds_and_postgres_casts_are_passed_unchanged(self):
        session = _Session()
        statement = "SELECT $1::bigint = ANY($2::bigint[]) OR $1::bigint IS NULL"
        asyncio.run(execute_sql(session, statement, 42, [42, 52]))
        self.assertEqual(
            session.raw_connection.calls,
            [(statement, (42, [42, 52]))],
        )

    def test_result_helpers_preserve_mapping_and_scalar_behavior(self):
        session = _Session()
        self.assertEqual(asyncio.run(fetch_all(session, "SELECT 7")), [{"value": 7}])
        self.assertEqual(asyncio.run(fetch_one(session, "SELECT 7")), {"value": 7})
        self.assertEqual(asyncio.run(fetch_value(session, "SELECT 7")), 7)

    def test_ai_raw_query_sets_read_only_transaction_and_timeout(self):
        session = _Session()
        executor = SQLAlchemyExecutor(lambda: session)
        rows = asyncio.run(executor.fetch_read_only("SELECT 7 AS value"))
        self.assertEqual(rows, [{"value": 7}])
        self.assertEqual(
            session.statements,
            ["SET TRANSACTION READ ONLY", "SET LOCAL statement_timeout = '5s'"],
        )
        self.assertEqual(session.raw_connection.calls[0][0], "SELECT 7 AS value")
