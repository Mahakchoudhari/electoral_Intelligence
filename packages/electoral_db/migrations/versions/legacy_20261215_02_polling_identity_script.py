"""Polling Identity: script repair proposal kinds and script_decode source."""
from alembic import op

revision = "legacy_20261215_02"
down_revision = "legacy_20261215_01"
branch_labels = None
depends_on = None

_NEW_KINDS = (
    "normalize_station_name",
    "set_booth_name",
    "link_station_locality",
    "link_booth_locality",
    "set_locality_type",
    "merge_duplicate_station",
    "investigate_village_conflict",
    "unresolved_encoding",
)

_KIND_CHECK = "kind IN (" + ",".join(f"'{k}'" for k in _NEW_KINDS) + ")"


def upgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "ALTER TABLE public.polling_identity_proposals "
        "DROP CONSTRAINT IF EXISTS polling_identity_proposals_kind_check"
    )
    op.execute(
        f"ALTER TABLE public.polling_identity_proposals "
        f"ADD CONSTRAINT polling_identity_proposals_kind_check CHECK ({_KIND_CHECK})"
    )
    op.execute(
        "ALTER TABLE public.polling_identity_proposals "
        "DROP CONSTRAINT IF EXISTS polling_identity_proposals_source_check"
    )
    op.execute(
        "ALTER TABLE public.polling_identity_proposals "
        "ADD CONSTRAINT polling_identity_proposals_source_check "
        "CHECK (source IN ('deterministic','ai','hybrid','manual','script_decode'))"
    )


def downgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "DELETE FROM public.polling_identity_proposals "
        "WHERE kind IN ('link_booth_locality','investigate_village_conflict','unresolved_encoding') "
        "OR source = 'script_decode'"
    )
    op.execute(
        "ALTER TABLE public.polling_identity_proposals "
        "DROP CONSTRAINT IF EXISTS polling_identity_proposals_source_check"
    )
    op.execute(
        "ALTER TABLE public.polling_identity_proposals "
        "ADD CONSTRAINT polling_identity_proposals_source_check "
        "CHECK (source IN ('deterministic','ai','hybrid','manual'))"
    )
    op.execute(
        "ALTER TABLE public.polling_identity_proposals "
        "DROP CONSTRAINT IF EXISTS polling_identity_proposals_kind_check"
    )
    op.execute(
        "ALTER TABLE public.polling_identity_proposals "
        "ADD CONSTRAINT polling_identity_proposals_kind_check CHECK (kind IN ("
        "'normalize_station_name','set_booth_name','link_station_locality',"
        "'set_locality_type','merge_duplicate_station'))"
    )