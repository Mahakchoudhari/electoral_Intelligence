"""Drop polling_stations and ps_id; add location geometry to election_booths.

Revision ID: 20261214_07
Revises: legacy_20261211_06
Create Date: 2026-12-14
"""
from alembic import op
import sqlalchemy as sa


revision = "20261214_07"
down_revision = "legacy_20261211_06"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE election_booths DROP CONSTRAINT IF EXISTS election_booths_ps_id_fkey")
    op.execute("ALTER TABLE election_booths DROP COLUMN IF EXISTS ps_id")
    op.execute("DROP TABLE IF EXISTS polling_stations CASCADE")
    op.execute("ALTER TABLE election_booths ADD COLUMN IF NOT EXISTS location geometry(Point, 4326)")


def downgrade() -> None:
    op.execute("ALTER TABLE election_booths DROP COLUMN IF EXISTS location")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS polling_stations (
            ps_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            ac_no BIGINT NOT NULL REFERENCES ac(ac_no),
            name TEXT NOT NULL,
            location geometry(Point, 4326),
            CONSTRAINT uq_polling_station_ac_name UNIQUE (ac_no, name)
        )
        """
    )
    op.execute("ALTER TABLE election_booths ADD COLUMN IF NOT EXISTS ps_id BIGINT REFERENCES polling_stations(ps_id)")
