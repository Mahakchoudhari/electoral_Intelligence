"""Local, transactional initialization and verified adoption of Better NF.

The checkpoint contract is versioned migration evidence, not mutable ORM
metadata. This module never loads a service .env or prints connection values.
"""
from __future__ import annotations
import argparse
import asyncio
import hashlib
import importlib.util
import json
import os
from pathlib import Path
from typing import Any

import sqlparse
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from .session import sqlalchemy_async_url

CHECKPOINT = '20261209_03'
REFERENCE_DATABASES = {'electoral_live_replica', 'electoral_better_nf_replica'}


def snapshot_dir(config: Config) -> Path:
    return Path(config.get_main_option('script_location')).resolve() / 'snapshots'


def load_contract(directory: Path) -> dict:
    contract = json.loads((directory / 'better_nf_20261209.json').read_text())
    for name, digest in contract['artifacts'].items():
        if hashlib.sha256((directory / name).read_bytes()).hexdigest() != digest:
            raise RuntimeError(f'Immutable migration resource checksum mismatch: {name}')
    return contract


def application_manifest(connection) -> dict:
    """Logical app catalog; exclude provider/extension ownership and physical IDs."""
    connection.exec_driver_sql('SET LOCAL search_path=public,extensions')
    def rows(sql):
        return [dict(r) for r in connection.exec_driver_sql(sql).mappings()]
    table_filter = """n.nspname='public' AND c.relkind IN ('r','p')
        AND c.relname NOT IN ('alembic_version','spatial_ref_sys')
        AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid='pg_class'::regclass
                        AND d.objid=c.oid AND d.deptype='e')"""
    tables = rows(f"SELECT c.relname AS name,c.relkind::text AS kind,c.relrowsecurity AS rls,c.relforcerowsecurity AS force_rls FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE {table_filter} ORDER BY c.relname")
    columns = rows(f"""SELECT c.relname AS table_name,a.attname AS name,
        format_type(a.atttypid,a.atttypmod) AS type,a.attnotnull AS not_null,
        pg_get_expr(ad.adbin,ad.adrelid) AS default_expr,
        a.attidentity::text AS identity,a.attgenerated::text AS generated
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
        LEFT JOIN pg_attrdef ad ON ad.adrelid=c.oid AND ad.adnum=a.attnum
        WHERE {table_filter} ORDER BY c.relname,a.attnum""")
    constraints = rows(f"""SELECT c.relname AS table_name,k.conname AS name,k.contype::text AS type,
        pg_get_constraintdef(k.oid,true) AS definition,k.convalidated AS validated,
        k.condeferrable AS deferrable,k.condeferred AS deferred
        FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace WHERE {table_filter}
        ORDER BY c.relname,k.conname""")
    indexes = rows(f"""SELECT c.relname AS table_name,i.relname AS name,pg_get_indexdef(i.oid) AS definition,
        x.indisvalid AS valid,x.indisready AS ready FROM pg_index x
        JOIN pg_class c ON c.oid=x.indrelid JOIN pg_class i ON i.oid=x.indexrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace WHERE {table_filter} ORDER BY c.relname,i.relname""")
    sequences = rows("""SELECT c.relname AS name,format_type(s.seqtypid,NULL) AS type,s.seqstart AS start,
        s.seqincrement AS increment,s.seqmin AS min,s.seqmax AS max,s.seqcache AS cache,s.seqcycle AS cycle,
        p.relname AS owned_table,a.attname AS owned_column,d.deptype::text AS dependency
        FROM pg_sequence s JOIN pg_class c ON c.oid=s.seqrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        LEFT JOIN pg_depend d ON d.objid=c.oid AND d.classid='pg_class'::regclass
          AND d.refclassid='pg_class'::regclass AND d.deptype IN ('a','i')
        LEFT JOIN pg_class p ON p.oid=d.refobjid
        LEFT JOIN pg_attribute a ON a.attrelid=p.oid AND a.attnum=d.refobjsubid
        WHERE n.nspname='public' ORDER BY c.relname""")
    views = rows("""SELECT c.relname AS name,pg_get_viewdef(c.oid,true) AS definition
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind='v' AND NOT EXISTS
        (SELECT 1 FROM pg_depend d WHERE d.classid='pg_class'::regclass AND d.objid=c.oid AND d.deptype='e') ORDER BY c.relname""")
    policies = rows("""SELECT schemaname,tablename,policyname,permissive,roles::text,cmd,qual,with_check
        FROM pg_policies WHERE schemaname='public' ORDER BY tablename,policyname""")
    triggers = rows("""SELECT c.relname AS table_name,t.tgname AS name,pg_get_triggerdef(t.oid,true) AS definition
        FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND NOT t.tgisinternal ORDER BY c.relname,t.tgname""")
    functions = rows("""SELECT p.proname AS name,pg_get_function_identity_arguments(p.oid) AS arguments,
        pg_get_functiondef(p.oid) AS definition FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='public' AND p.prokind='f' AND p.proname<>'rls_auto_enable'
        AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid='pg_proc'::regclass AND d.objid=p.oid AND d.deptype='e')
        ORDER BY p.proname,pg_get_function_identity_arguments(p.oid)""")
    types = rows("""SELECT t.typname AS name,t.typtype::text AS kind,format_type(t.typbasetype,t.typtypmod) AS base,
        t.typnotnull AS not_null,t.typdefault AS default_expr,
        (SELECT string_agg(e.enumlabel,',' ORDER BY e.enumsortorder) FROM pg_enum e WHERE e.enumtypid=t.oid) AS labels
        FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace
        WHERE n.nspname='public' AND t.typtype IN ('e','d') ORDER BY t.typname""")
    geometry = rows("""SELECT f_table_name AS table_name,f_geometry_column AS name,coord_dimension,srid,type
        FROM geometry_columns WHERE f_table_schema='public' ORDER BY f_table_name,f_geometry_column""")
    ext = rows("SELECT n.nspname AS schema,e.extversion AS version FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='postgis'")
    return dict(tables=tables,columns=columns,constraints=constraints,indexes=indexes,sequences=sequences,
                views=views,policies=policies,triggers=triggers,functions=functions,types=types,geometry=geometry,postgis=ext)


def verify_checkpoint(connection, directory: Path) -> dict:
    expected = load_contract(directory)['manifest']
    actual = application_manifest(connection)
    mismatches = [key for key in expected if expected[key] != actual[key]]
    if mismatches:
        raise RuntimeError('Better NF checkpoint mismatch in: ' + ', '.join(mismatches)
                           + '. Legacy/data conversion or drift repair requires a separately reviewed migration; no DDL applied.')
    return actual


def initialize_or_validate_checkpoint(connection, directory: Path) -> None:
    contract = load_contract(directory)
    names = set(connection.exec_driver_sql("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename NOT IN ('alembic_version','spatial_ref_sys')").scalars())
    if names:
        verify_checkpoint(connection, directory)
        return
    ext = connection.exec_driver_sql("SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='postgis'").scalar()
    if ext and ext != 'extensions':
        raise RuntimeError('PostGIS must be provisioned in extensions for this checkpoint; it will not be moved automatically.')
    connection.exec_driver_sql('CREATE SCHEMA IF NOT EXISTS extensions')
    connection.exec_driver_sql('CREATE EXTENSION IF NOT EXISTS postgis WITH SCHEMA extensions')
    # Versioned DDL only; never Base.metadata.create_all().
    for statement in sqlparse.split((directory / 'better_nf_20261209.sql').read_text()):
        if statement.strip():
            connection.exec_driver_sql(statement)
    verify_checkpoint(connection, directory)


def bind_historical_metadata(migration_context) -> None:
    """Freeze revision _02's originally imported globals without editing its file."""
    directory = Path(migration_context.script.dir) / 'snapshots'
    load_contract(directory)  # verifies legacy resource checksum too
    path = directory / 'legacy_20261208.py'
    spec = importlib.util.spec_from_file_location('_electoral_legacy_metadata_20261208', path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    historical = migration_context.script.get_revision('20261208_02').module
    historical.Base = module.Base
    historical.MANAGED_TABLE_NAMES = module.MANAGED_TABLE_NAMES


def checked_url(value: str, action: str):
    url = sqlalchemy_async_url(value)
    if url.host not in {'127.0.0.1','localhost','::1'} or url.port != 55432:
        raise RuntimeError('This lifecycle command requires a loopback PostgreSQL endpoint on port 55432.')
    if url.database in REFERENCE_DATABASES:
        raise RuntimeError('Reference databases are excluded from lifecycle commands.')
    if action == 'init' and url.database == 'electoral_intelligence_dev':
        raise RuntimeError('init is forbidden on the canonical development database; use preflight/adopt.')
    return url


def alembic_config(path: Path, connection=None) -> Config:
    config = Config(str(path.resolve()))
    if connection is not None:
        config.attributes['connection'] = connection
    return config


def perform(connection, config: Config, action: str, apply: bool) -> dict:
    directory = snapshot_dir(config)
    ctx = MigrationContext.configure(connection)
    current = ctx.get_current_revision()
    if action == 'adopt' and apply:
        # Keep verified table definitions and application rows stable through
        # the marker transaction; the documented procedure also quiesces DDL.
        connection.exec_driver_sql("SET LOCAL lock_timeout='10s'")
        names = [row['name'] for row in load_contract(directory)['manifest']['tables']]
        quoted = ', '.join('public."'+name.replace('"','""')+'"' for name in names)
        connection.exec_driver_sql('LOCK TABLE '+quoted+' IN SHARE MODE')
    if action == 'init':
        count = connection.exec_driver_sql("SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tablename<>'spatial_ref_sys'").scalar()
        if count or current:
            raise RuntimeError('init requires an empty application schema and no revision marker.')
        initialize_or_validate_checkpoint(connection, directory)
    else:
        verify_checkpoint(connection, directory)
    if action in {'init','adopt'}:
        if current not in (None, CHECKPOINT):
            raise RuntimeError('Unexpected revision marker; refusing to overwrite migration history.')
        if action == 'adopt' and not apply:
            raise RuntimeError('Adoption marker requires the explicit --apply option after reviewed preflight.')
        config.attributes['lifecycle_verified'] = True
        config.attributes['command_name'] = 'stamp'
        command.stamp(config, CHECKPOINT)
    return {'checkpoint': CHECKPOINT, 'schema_verified': True, 'marker_written':action in {'init','adopt'}, 'previous_revision':current}


async def run_action(config_path: Path, action: str, apply: bool = False) -> dict:
    url = checked_url(os.environ.get('DATABASE_URL',''), action)
    engine = create_async_engine(url, connect_args={'prepared_statement_cache_size':0,'server_settings':{'search_path':'public,extensions'}})
    try:
        async with engine.begin() as connection:
            if action == 'preflight':
                await connection.exec_driver_sql('SET TRANSACTION READ ONLY')
            return await connection.run_sync(lambda sync: perform(sync,alembic_config(config_path,sync),action,apply))
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['init','preflight','adopt'])
    parser.add_argument('--config',type=Path,default=Path('packages/electoral_db/alembic.ini'))
    parser.add_argument('--apply',action='store_true',help='explicitly write the verified adoption marker')
    args=parser.parse_args()
    try:
        print(json.dumps(asyncio.run(run_action(args.config,args.action,args.apply)),indent=2))
        return 0
    except Exception as exc:
        # Do not emit driver exceptions or URLs (which may contain connection secrets).
        if isinstance(exc,RuntimeError):print(str(exc))
        else:print('Lifecycle check failed; transaction rolled back. Inspect using a protected local diagnostic session.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
