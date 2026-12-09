"""Registration and public import contracts for the domain split."""
import importlib
import unittest

from electoral_db import connection, session
from electoral_db import models


class DomainRegistrationTests(unittest.TestCase):
    def test_every_table_has_one_domain_and_the_shared_registry(self):
        domains = ("geography", "elections", "polling", "caller", "imports", "localities")
        owned = []
        for name in domains:
            module = importlib.import_module(f"electoral_db.models.{name}")
            self.assertIs(module.Base, models.Base)
            for symbol in module.__all__:
                obj = getattr(module, symbol)
                self.assertIs(getattr(models, symbol), obj)
                if symbol.endswith("_TABLE"):
                    self.assertIs(obj.metadata, models.Base.metadata)
                    owned.append(obj.name)
        self.assertEqual(len(owned), len(set(owned)))
        self.assertEqual(set(owned), set(models.MANAGED_TABLE_NAMES))
        # Resolve cross-domain FKs only after the public registry imports every domain.
        for table in models.Base.metadata.tables.values():
            for foreign_key in table.foreign_keys:
                self.assertIs(foreign_key.column.table.metadata, models.Base.metadata)

    def test_session_alias_keeps_existing_connection_api_identity(self):
        for name in connection.__all__:
            self.assertIs(getattr(connection, name), getattr(session, name))

    def test_domain_model_classes_use_the_public_table_objects(self):
        for name in models.__all__:
            obj = getattr(models, name)
            if isinstance(obj, type) and hasattr(obj, "__table__"):
                self.assertIs(obj.__table__, models.Base.metadata.tables[obj.__table__.name])
