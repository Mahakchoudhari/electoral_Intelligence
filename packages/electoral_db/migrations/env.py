"""Canonical Alembic migration environment; no implicit environment connections."""
from alembic import context
from electoral_db.application_models import Base
from electoral_db.baseline import identity, verify_artifacts, REVISION
verify_artifacts()
cfg=context.config
c=cfg.attributes.get('connection')
operation=cfg.attributes.get('operation')
if c is None or operation not in {'adopt','upgrade','downgrade','current','check'}:
    raise RuntimeError('Use guarded electoral_db.baseline API; implicit targets and direct stamp are prohibited')
identity(c,write=operation not in {'current','check'})
if operation=='adopt' and (not cfg.attributes.get('verified_adoption') or context.get_revision_argument()!=REVISION):
    raise RuntimeError('Adoption requires exact schema verification and baseline revision')
from electoral_db.legacy_models import Base as BaselineBase
metadata=BaselineBase.metadata if operation=='adopt' else Base.metadata
context.configure(connection=c,target_metadata=metadata,compare_type=True,compare_server_default=True,
    include_object=lambda obj,name,type_,reflected,compare_to: not (type_=='table' and name=='spatial_ref_sys'),version_table='alembic_version')
with context.begin_transaction():context.run_migrations()
