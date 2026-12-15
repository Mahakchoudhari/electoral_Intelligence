"""Isolated baseline lifecycle and target safety guards. Never reads service environment files."""
from __future__ import annotations
import argparse, hashlib, json
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from alembic import command
from alembic.config import Config

REVISION = 'legacy_20261210_01'
PORT = 55434
DATABASES = frozenset({
    'legacy_village_clone','legacy_village_empty',
    'legacy_gis_integrity','legacy_gis_integrity_empty',
    'legacy_source_01','legacy_adopt_01','legacy_rebuild_01','legacy_write_01','legacy_refresh_01',
    'legacy_p2_migrate','legacy_p2_empty','legacy_p2_api','legacy_p2_replay',
    'legacy_p3b_caller','legacy_p4_combined',
    'legacy_p5_rehearse_a','legacy_p5_rehearse_b','legacy_p5_failtest',
})
ROOT = Path(__file__).resolve().parents[4]
EXPECTED = Path(__file__).with_name('schema_signature.json')

# Explicitly authorized Neon pre-production only (Phase 6). Fail-closed elsewhere.
AUTHORIZED_REMOTE_PREPROD_HOST = 'ep-dry-hill-bixv1rls.c-5.ap-southeast-1.aws.neon.tech'
AUTHORIZED_REMOTE_PREPROD_DB = 'neondb'
AUTHORIZED_REMOTE_APPROVAL = 'I_AUTHORIZE_NEW_PRE_PROD_ONLY'
# Separately reviewed Neon final production only (Phase 7). Never reuse pre-prod approval.
AUTHORIZED_REMOTE_FINAL_PROD_HOST = 'ep-bold-mud-bie6lb5d.c-5.ap-southeast-1.aws.neon.tech'
AUTHORIZED_REMOTE_FINAL_PROD_DB = 'neondb'
AUTHORIZED_REMOTE_FINAL_PROD_APPROVAL = 'I_AUTHORIZE_FINAL_PROD_ONLY'
_FORBIDDEN_REMOTE_HOST_MARKERS = frozenset({
    'ep-tiny-rice-biag0wpz',   # NEW_NEON
    'ep-red-feather-biy9axgx', # Neon DEV
    'pooler.supabase.com',    # LIVE_PROD
    'supabase.co',
})
_ALLOWED_REMOTE_QUERY = frozenset({'sslmode', 'sslrootcert', 'channel_binding'})
_remote_auth: ContextVar[dict | None] = ContextVar('legacy_remote_auth', default=None)

def remote_authorization() -> dict | None:
    return _remote_auth.get()

def _assert_remote_host_safe(host: str) -> None:
    lowered = host.lower()
    if '-pooler' in lowered:
        raise RuntimeError('Pooled remote endpoints are refused; use the direct endpoint')
    if any(marker in lowered for marker in _FORBIDDEN_REMOTE_HOST_MARKERS):
        raise RuntimeError('Forbidden remote host marker')

def authorize_remote_preprod(*, host: str, database: str, approval: str):
    """Enable a single fail-closed remote write context for NEW_PRE_PROD."""
    if approval != AUTHORIZED_REMOTE_APPROVAL:
        raise RuntimeError('Remote pre-production authorization phrase rejected')
    if host != AUTHORIZED_REMOTE_PREPROD_HOST:
        raise RuntimeError('Remote host is not the authorized NEW_PRE_PROD endpoint')
    if database != AUTHORIZED_REMOTE_PREPROD_DB:
        raise RuntimeError('Remote database name is not the authorized NEW_PRE_PROD database')
    if host == AUTHORIZED_REMOTE_FINAL_PROD_HOST:
        raise RuntimeError('FINAL_PROD host cannot be authorized with NEW_PRE_PROD approval')
    _assert_remote_host_safe(host)
    return _remote_auth.set({
        'mode': 'new_pre_prod',
        'host': host,
        'database': database,
    })

def authorize_remote_final_prod(*, host: str, database: str, approval: str):
    """Enable a single fail-closed remote write context for FINAL_PROD only."""
    if approval != AUTHORIZED_REMOTE_FINAL_PROD_APPROVAL:
        raise RuntimeError('Remote final-production authorization phrase rejected')
    if host != AUTHORIZED_REMOTE_FINAL_PROD_HOST:
        raise RuntimeError('Remote host is not the authorized FINAL_PROD endpoint')
    if database != AUTHORIZED_REMOTE_FINAL_PROD_DB:
        raise RuntimeError('Remote database name is not the authorized FINAL_PROD database')
    if host == AUTHORIZED_REMOTE_PREPROD_HOST:
        raise RuntimeError('NEW_PRE_PROD host cannot be authorized with FINAL_PROD approval')
    _assert_remote_host_safe(host)
    return _remote_auth.set({
        'mode': 'final_prod',
        'host': host,
        'database': database,
    })

@contextmanager
def remote_preprod_authorization(*, host: str, database: str, approval: str):
    token = authorize_remote_preprod(host=host, database=database, approval=approval)
    try:
        yield
    finally:
        _remote_auth.reset(token)

@contextmanager
def remote_final_prod_authorization(*, host: str, database: str, approval: str):
    token = authorize_remote_final_prod(host=host, database=database, approval=approval)
    try:
        yield
    finally:
        _remote_auth.reset(token)

def require_target(url, *, write=False):
    u = make_url(url) if isinstance(url,str) else url
    auth = _remote_auth.get()
    if auth is not None:
        query_keys = set(u.query.keys()) if u.query else set()
        if query_keys - _ALLOWED_REMOTE_QUERY:
            raise RuntimeError('Rejected remote target: unsupported query override')
        if u.host != auth['host'] or u.database != auth['database']:
            raise RuntimeError('Rejected remote target: authorization host/database mismatch')
        if any(marker in (u.host or '').lower() for marker in _FORBIDDEN_REMOTE_HOST_MARKERS):
            raise RuntimeError('Rejected remote target: forbidden host')
        return u.database
    if (u.host != '127.0.0.1' or u.port != PORT or u.database not in DATABASES
        or u.username != 'postgres' or u.query or (write and u.database == 'legacy_source_01')):
        raise RuntimeError('Rejected target: only registered disposable loopback databases are allowed')
    return u.database

def engine(database):
    if database not in DATABASES: raise RuntimeError('Unregistered disposable database')
    return sa.create_engine(sa.URL.create('postgresql+psycopg',username='postgres',host='127.0.0.1',port=PORT,database=database),hide_parameters=True)

def remote_engine(url: str):
    """Build a psycopg engine for an authorized remote pre-prod URL."""
    require_target(url, write=True)
    u = make_url(url)
    if u.get_backend_name() == 'postgresql' and u.drivername == 'postgresql':
        u = u.set(drivername='postgresql+psycopg')
    return sa.create_engine(u, hide_parameters=True)

def identity(c, *, write=False):
    expected=require_target(c.engine.url,write=write)
    auth = _remote_auth.get()
    db,addr,port=c.exec_driver_sql('select current_database(), inet_server_addr()::text, inet_server_port()').one()
    if db!=expected:
        raise RuntimeError('Database identity mismatch')
    if auth is not None:
        if db != auth['database']:
            raise RuntimeError('Remote database identity mismatch')
        if port != 5432:
            raise RuntimeError('Expected direct remote connection (server port 5432)')
        # Neon returns a private address for inet_server_addr; require non-null.
        if addr is None:
            raise RuntimeError('Remote server address unavailable')
        if c.engine.url.host != auth['host']:
            raise RuntimeError('Remote engine host drifted from authorization')
    else:
        if port!=5432 or addr is None:
            raise RuntimeError('Database identity mismatch')
    if c.scalar(sa.text("select extversion from pg_extension where extname='postgis'")) != '3.6.4':
        raise RuntimeError('Expected PostGIS 3.6.4')

def schema_signature(c):
    """Catalog definitions, excluding extension-owned objects and Alembic tracking."""
    c.exec_driver_sql("SET LOCAL search_path=public,pg_catalog")
    queries={
    'schemas': "select nspname from pg_namespace where nspname !~ '^pg_' and nspname <> 'information_schema' order by 1",
    'extensions': "select extname, extversion, n.nspname from pg_extension e join pg_namespace n on n.oid=e.extnamespace order by 1",
    'relations': "select relname,relkind,relrowsecurity,relforcerowsecurity,relpersistence,coalesce(pg_get_partkeydef(c.oid),'') from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname='public' and relkind in ('r','p','v','m','f') and relname<>'alembic_version' and not exists(select 1 from pg_depend d where d.classid='pg_class'::regclass and d.objid=c.oid and d.deptype='e') order by 1",
    'columns': "select c.relname,a.attname,a.attnum,format_type(a.atttypid,a.atttypmod),a.attnotnull,a.attidentity,a.attgenerated,pg_get_expr(d.adbin,d.adrelid),co.collname from pg_attribute a join pg_class c on c.oid=a.attrelid join pg_namespace n on n.oid=c.relnamespace left join pg_attrdef d on d.adrelid=c.oid and d.adnum=a.attnum left join pg_collation co on co.oid=a.attcollation where n.nspname='public' and a.attnum>0 and not a.attisdropped and c.relkind in ('r','p','v','m','f') and c.relname not in ('alembic_version','spatial_ref_sys') order by c.relname,a.attnum",
    'constraints': "select c.relname,conname,contype,pg_get_constraintdef(k.oid),condeferrable,condeferred,convalidated from pg_constraint k join pg_class c on c.oid=k.conrelid join pg_namespace n on n.oid=c.relnamespace where n.nspname='public' and c.relname not in ('alembic_version','spatial_ref_sys') order by 1,2",
    'indexes': "select t.relname,i.relname,pg_get_indexdef(i.oid),x.indisvalid,x.indisready from pg_index x join pg_class i on i.oid=x.indexrelid join pg_class t on t.oid=x.indrelid join pg_namespace n on n.oid=t.relnamespace where n.nspname='public' and t.relname not in ('alembic_version','spatial_ref_sys') order by 1,2",
    'sequences': "select c.relname,format_type(s.seqtypid,null),seqstart,seqincrement,seqmax,seqmin,seqcache,seqcycle, coalesce(t.relname,''),coalesce(a.attname,''),coalesce(d.deptype,'') from pg_sequence s join pg_class c on c.oid=s.seqrelid join pg_namespace n on n.oid=c.relnamespace left join pg_depend d on d.classid='pg_class'::regclass and d.objid=c.oid and d.deptype in ('a','i') left join pg_class t on t.oid=d.refobjid left join pg_attribute a on a.attrelid=d.refobjid and a.attnum=d.refobjsubid where n.nspname='public' order by 1",
    'functions': "select p.proname,pg_get_function_identity_arguments(p.oid),pg_get_functiondef(p.oid) from pg_proc p join pg_namespace n on n.oid=p.pronamespace where n.nspname='public' and p.prokind<>'a' and not exists(select 1 from pg_depend d where d.classid='pg_proc'::regclass and d.objid=p.oid and d.deptype='e') order by 1,2",
    'triggers': "select c.relname,t.tgname,pg_get_triggerdef(t.oid),t.tgenabled from pg_trigger t join pg_class c on c.oid=t.tgrelid join pg_namespace n on n.oid=c.relnamespace where n.nspname='public' and not t.tgisinternal order by 1,2",
    'event_triggers': "select evtname,evtevent,evtenabled,evttags,p.proname from pg_event_trigger e join pg_proc p on p.oid=e.evtfoid order by 1",
    'views': "select c.relname,pg_get_viewdef(c.oid) from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname='public' and c.relkind in ('v','m') and not exists(select 1 from pg_depend d where d.classid='pg_class'::regclass and d.objid=c.oid and d.deptype='e') order by 1",
    'policies': "select tablename,policyname,permissive,roles,cmd,qual,with_check from pg_policies where schemaname='public' order by 1,2",
    }
    return {k:[list(row) for row in c.exec_driver_sql(q)] for k,q in queries.items()}

def fingerprints(c):
    from .legacy_models import MANAGED_TABLE_NAMES
    result={}
    for n in sorted(MANAGED_TABLE_NAMES):
        h=hashlib.sha256(); count=0
        for row in c.exec_driver_sql(f'''select encode(sha256(convert_to(row_to_json(t)::text,'UTF8')),'hex') from public."{n}" t order by 1'''):
            h.update(row[0].encode()); count+=1
        result[n]={'rows':count,'sha256':h.hexdigest()}
    seq={}
    for (name,) in c.exec_driver_sql("select c.relname from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname='public' and c.relkind='S' order by 1"):
        seq[name]=list(c.exec_driver_sql(f'select last_value,is_called from public."{name}"').one())
    return {'tables':result,'sequence_state':seq}

def verify_artifacts():
    package=ROOT/'packages/electoral_db'
    for name,digest in json.loads((package/'migrations/manifest.json').read_text()).items():
        if hashlib.sha256((package/name).read_bytes()).hexdigest()!=digest:
            raise RuntimeError('Immutable legacy artifact checksum mismatch: '+name)

def verify(c):
    verify_artifacts()
    actual=schema_signature(c)
    if actual != json.loads(EXPECTED.read_text()):
        groups=[k for k in actual if actual[k]!=json.loads(EXPECTED.read_text())[k]]
        raise RuntimeError('Legacy schema mismatch: '+', '.join(groups))
    return actual

def config(c, operation):
    cfg=Config(str(ROOT/'packages/electoral_db/alembic.ini')); cfg.attributes['connection']=c; cfg.attributes['operation']=operation
    return cfg

def adopt(c):
    identity(c,write=True)
    verify_artifacts()
    from alembic.script import ScriptDirectory
    script=ScriptDirectory.from_config(config(c,'adopt'))
    baseline=script.get_revision(REVISION)
    if baseline is None or baseline.down_revision is not None:
        raise RuntimeError('Wrong baseline migration lineage')
    from .legacy_models import MANAGED_TABLE_NAMES
    c.exec_driver_sql('LOCK TABLE '+', '.join('public."'+n+'"' for n in sorted(MANAGED_TABLE_NAMES))+' IN SHARE MODE')
    verify(c)
    exists=c.scalar(sa.text("select to_regclass('public.alembic_version') is not null"))
    if exists:
        revisions=c.exec_driver_sql('select version_num from public.alembic_version').scalars().all()
        if revisions != [REVISION]: raise RuntimeError('Unexpected Alembic marker; adoption refused')
    cfg=config(c, "adopt");cfg.attributes['verified_adoption']=True
    command.stamp(cfg,REVISION)
    verify(c)

def main():
    p=argparse.ArgumentParser();p.add_argument('action',choices=['verify','adopt','upgrade','current','check']);p.add_argument('--database',required=True,choices=sorted(DATABASES));a=p.parse_args()
    e=engine(a.database)
    try:
        with e.begin() as c:
            write=a.action in {'adopt','upgrade'}
            if not write:c.exec_driver_sql('SET TRANSACTION READ ONLY')
            identity(c,write=write)
            if a.action=='verify':verify(c)
            elif a.action=='adopt':adopt(c)
            elif a.action=='upgrade':command.upgrade(config(c, 'upgrade'),'head')
            elif a.action=='current':command.current(config(c, 'current'))
            else: command.check(config(c, 'check'))
        print(a.action+' PASS: '+a.database)
    finally:e.dispose()
if __name__=='__main__':main()
