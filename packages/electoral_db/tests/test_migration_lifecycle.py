"""Safety/immutability contracts; database workflows run explicitly on clones."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from alembic.config import Config
from alembic.script import ScriptDirectory

from electoral_db.models import Base
from electoral_db.migration_lifecycle import checked_url, load_contract, bind_historical_metadata

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = ROOT / 'packages/electoral_db'


class LifecycleSafetyTests(unittest.TestCase):
    def test_reference_remote_and_canonical_initialization_are_rejected(self):
        for database in ('electoral_live_replica','electoral_better_nf_replica'):
            with self.assertRaisesRegex(RuntimeError,'Reference'):
                checked_url('postgresql://localhost:55432/'+database,'preflight')
        with self.assertRaisesRegex(RuntimeError,'loopback'):
            checked_url('postgresql://remote.invalid:55432/db','preflight')
        with self.assertRaisesRegex(RuntimeError,'init is forbidden'):
            checked_url('postgresql://localhost:55432/electoral_intelligence_dev','init')
        self.assertEqual(checked_url('postgresql://localhost:55432/disposable','init').database,'disposable')

    def test_frozen_artifact_tampering_is_detected(self):
        source=PACKAGE/'migrations/snapshots'
        with tempfile.TemporaryDirectory() as temp:
            dest=Path(temp)/'snapshots';shutil.copytree(source,dest)
            load_contract(dest)
            with (dest/'better_nf_20261209.sql').open('a') as f:f.write('\n-- unexpected edit\n')
            with self.assertRaisesRegex(RuntimeError,'checksum mismatch'):
                load_contract(dest)

    def test_historical_revision_uses_its_original_metadata_not_current_base(self):
        script=ScriptDirectory.from_config(Config(str(PACKAGE/'alembic.ini')))
        bind_historical_metadata(SimpleNamespace(script=script))
        old=script.get_revision('20261208_02').module
        self.assertIsNot(old.Base,Base)
        self.assertEqual(len(old.Base.metadata.tables),24)
        self.assertIn('localities',old.Base.metadata.tables)
        self.assertNotIn('states',old.Base.metadata.tables)
        self.assertIn('states',Base.metadata.tables)

    def test_frozen_contract_covers_structural_features_beyond_autogenerate(self):
        manifest=load_contract(PACKAGE/'migrations/snapshots')['manifest']
        self.assertEqual(len(manifest['tables']),22)
        self.assertEqual(len(manifest['columns']),184)
        self.assertEqual(len(manifest['constraints']),95)
        self.assertEqual(sum(c['generated']!='' for c in manifest['columns']),2)
        self.assertEqual(len(manifest['views']),3)
        self.assertEqual(manifest['postgis'][0]['schema'],'extensions')
        self.assertTrue(all(t['rls'] for t in manifest['tables']))
