"""Imports models aligned to the frozen Better NF structural reference."""

import sqlalchemy as sa
from sqlalchemy import BIGINT, INTEGER, NUMERIC, TEXT, TIMESTAMP, Text
from sqlalchemy.dialects.postgresql import JSONB
from geoalchemy2 import Geometry
from .base import Base


IMPORT_BATCHES_TABLE = sa.Table(
    'import_batches', Base.metadata,
    sa.Column('batch_id', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('election_id', BIGINT(), nullable=False),
    sa.Column('source_file', TEXT(), nullable=True),
    sa.Column('started_at', TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=True),
    sa.Column('completed_at', TIMESTAMP(timezone=True), nullable=True),
    sa.Column('status', TEXT(), server_default=sa.text("'PENDING'::text"), nullable=True),
    sa.Column('total_rows', INTEGER(), nullable=True),
    sa.Column('imported_rows', INTEGER(), nullable=True),
    sa.Column('failed_rows', INTEGER(), nullable=True),
    sa.PrimaryKeyConstraint('batch_id', name='import_batches_pkey'),
    sa.ForeignKeyConstraint(['election_id'], ['elections.election_id'], name='import_batches_election_id_fkey'),
)

class ImportBatches(Base):
    __table__ = IMPORT_BATCHES_TABLE


STAGING_ELECTION_CSV_TABLE = sa.Table(
    'staging_election_csv', Base.metadata,
    sa.Column('staging_id', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('batch_id', BIGINT(), nullable=False),
    sa.Column('source_file', TEXT(), nullable=True),
    sa.Column('ac_no', TEXT(), nullable=True),
    sa.Column('ac_name', TEXT(), nullable=True),
    sa.Column('booth_no', TEXT(), nullable=True),
    sa.Column('village_code', TEXT(), nullable=True),
    sa.Column('village', TEXT(), nullable=True),
    sa.Column('ward_name', TEXT(), nullable=True),
    sa.Column('area_type', TEXT(), nullable=True),
    sa.Column('station_name_raw', TEXT(), nullable=True),
    sa.Column('station_name_norm', TEXT(), nullable=True),
    sa.Column('village_confidence', TEXT(), nullable=True),
    sa.Column('electors', TEXT(), nullable=True),
    sa.Column('votes_polled', TEXT(), nullable=True),
    sa.Column('valid_votes', TEXT(), nullable=True),
    sa.Column('votes_itemised', TEXT(), nullable=True),
    sa.Column('votes_other_nota', TEXT(), nullable=True),
    sa.Column('candidate_votes', JSONB(astext_type=Text()), nullable=True),
    sa.Column('raw_data', JSONB(astext_type=Text()), nullable=True),
    sa.Column('matched_ps_id', BIGINT(), nullable=True),
    sa.Column('match_status', TEXT(), server_default=sa.text("'PENDING'::text"), nullable=True),
    sa.Column('match_confidence', NUMERIC(), nullable=True),
    sa.Column('validation_error', TEXT(), nullable=True),
    sa.Column('source_line', INTEGER(), nullable=True),
    sa.PrimaryKeyConstraint('staging_id', name='staging_election_csv_pkey'),
    sa.ForeignKeyConstraint(['batch_id'], ['import_batches.batch_id'], name='staging_election_csv_batch_id_fkey'),
    sa.ForeignKeyConstraint(['matched_ps_id'], ['polling_stations.ps_id'], name='staging_election_csv_matched_ps_id_fkey'),
    sa.UniqueConstraint('batch_id', 'source_line', name='staging_election_csv_batch_id_source_line_key'),
)

class StagingElectionCsv(Base):
    __table__ = STAGING_ELECTION_CSV_TABLE

__all__ = ['IMPORT_BATCHES_TABLE', 'ImportBatches', 'STAGING_ELECTION_CSV_TABLE', 'StagingElectionCsv']
