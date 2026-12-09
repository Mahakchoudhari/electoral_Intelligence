"""Polling models aligned to the frozen Better NF structural reference."""

import sqlalchemy as sa
from sqlalchemy import BIGINT, INTEGER, NUMERIC, TEXT, TIMESTAMP
from geoalchemy2 import Geometry
from .base import Base


POLLING_STATIONS_TABLE = sa.Table(
    'polling_stations', Base.metadata,
    sa.Column('ps_id', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('ac_no', BIGINT(), nullable=False),
    sa.Column('name', TEXT(), nullable=False),
    sa.Column('normalized_name', TEXT(), sa.Computed("upper(TRIM(BOTH FROM regexp_replace(name, '\\s+'::text, ' '::text, 'g'::text)))", persisted=True), nullable=True),
    sa.Column('address', TEXT(), nullable=True),
    sa.Column('station_code', TEXT(), nullable=True),
    sa.Column('location', Geometry(geometry_type='GEOMETRY', srid=-1, spatial_index=False), nullable=True),
    sa.Column('created_at', TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=True),
    sa.Column('identity_disambiguator', TEXT(), server_default=sa.text("''::text"), nullable=False),
    sa.PrimaryKeyConstraint('ps_id', name='polling_stations_pkey'),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='polling_stations_ac_no_fkey'),
    sa.UniqueConstraint('ps_id', 'ac_no', name='polling_stations_ps_id_ac_no_key'),
    sa.UniqueConstraint('station_code', name='polling_stations_station_code_key'),
)
POLLING_STATIONS_TABLE.append_constraint(sa.Index('idx_station_location', POLLING_STATIONS_TABLE.c['location'], unique=False, postgresql_using='gist'))
POLLING_STATIONS_TABLE.append_constraint(sa.Index('idx_station_name', POLLING_STATIONS_TABLE.c['ac_no'], POLLING_STATIONS_TABLE.c['normalized_name'], unique=False))
POLLING_STATIONS_TABLE.append_constraint(sa.Index('uq_station_identity', POLLING_STATIONS_TABLE.c['ac_no'], sa.text("regexp_replace(upper(name), '[^[:alnum:]]'::text, ''::text, 'g'::text)"), sa.text('lower(btrim(identity_disambiguator))'), unique=True))

class PollingStations(Base):
    __table__ = POLLING_STATIONS_TABLE


ELECTION_BOOTHS_TABLE = sa.Table(
    'election_booths', Base.metadata,
    sa.Column('booth_id', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('election_id', BIGINT(), nullable=False),
    sa.Column('ac_no', BIGINT(), nullable=False),
    sa.Column('ps_id', BIGINT(), nullable=False),
    sa.Column('village_id', BIGINT(), nullable=True),
    sa.Column('ward_id', BIGINT(), nullable=True),
    sa.Column('booth_no', INTEGER(), nullable=False),
    sa.Column('area_type', TEXT(), server_default=sa.text("'UNKNOWN'::text"), nullable=False),
    sa.Column('station_name_override', TEXT(), nullable=True),
    sa.Column('source_file', TEXT(), nullable=True),
    sa.Column('source_line', INTEGER(), nullable=True),
    sa.PrimaryKeyConstraint('booth_id', name='election_booths_pkey'),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='election_booths_ac_no_fkey'),
    sa.ForeignKeyConstraint(['election_id'], ['elections.election_id'], name='election_booths_election_id_fkey'),
    sa.ForeignKeyConstraint(['ps_id', 'ac_no'], ['polling_stations.ps_id', 'polling_stations.ac_no'], name='election_booths_ps_id_ac_no_fkey'),
    sa.ForeignKeyConstraint(['village_id', 'ac_no'], ['villages.village_id', 'villages.ac_no'], name='election_booths_village_id_ac_no_fkey'),
    sa.ForeignKeyConstraint(['ward_id', 'ac_no'], ['urban_wards.ward_id', 'urban_wards.ac_no'], name='election_booths_ward_id_ac_no_fkey'),
    sa.UniqueConstraint('booth_id', 'election_id', 'ac_no', name='election_booths_booth_id_election_id_ac_no_key'),
    sa.UniqueConstraint('election_id', 'ac_no', 'booth_no', name='election_booths_election_id_ac_no_booth_no_key'),
    sa.CheckConstraint("area_type = ANY (ARRAY['RURAL'::text, 'URBAN'::text, 'UNKNOWN'::text])", name='election_booths_area_type_check'),
    sa.CheckConstraint('booth_no > 0', name='election_booths_booth_no_check'),
    sa.CheckConstraint("area_type = 'RURAL'::text AND ward_id IS NULL OR area_type = 'URBAN'::text AND village_id IS NULL OR area_type = 'UNKNOWN'::text AND (village_id IS NULL OR ward_id IS NULL)", name='election_booths_check'),
)
ELECTION_BOOTHS_TABLE.append_constraint(sa.Index('idx_booth_station', ELECTION_BOOTHS_TABLE.c['ps_id'], ELECTION_BOOTHS_TABLE.c['ac_no'], unique=False))
ELECTION_BOOTHS_TABLE.append_constraint(sa.Index('idx_booth_village', ELECTION_BOOTHS_TABLE.c['village_id'], ELECTION_BOOTHS_TABLE.c['ac_no'], unique=False))
ELECTION_BOOTHS_TABLE.append_constraint(sa.Index('idx_booth_ward', ELECTION_BOOTHS_TABLE.c['ward_id'], ELECTION_BOOTHS_TABLE.c['ac_no'], unique=False))

class ElectionBooths(Base):
    __table__ = ELECTION_BOOTHS_TABLE


BOOTH_HISTORY_TABLE = sa.Table(
    'booth_history', Base.metadata,
    sa.Column('history_id', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('old_booth_id', BIGINT(), nullable=False),
    sa.Column('new_booth_id', BIGINT(), nullable=False),
    sa.Column('change_type', TEXT(), nullable=False),
    sa.Column('match_confidence', NUMERIC(), nullable=True),
    sa.Column('remarks', TEXT(), nullable=True),
    sa.Column('created_at', TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=True),
    sa.PrimaryKeyConstraint('history_id', name='booth_history_pkey'),
    sa.ForeignKeyConstraint(['new_booth_id'], ['election_booths.booth_id'], name='booth_history_new_booth_id_fkey'),
    sa.ForeignKeyConstraint(['old_booth_id'], ['election_booths.booth_id'], name='booth_history_old_booth_id_fkey'),
    sa.UniqueConstraint('old_booth_id', 'new_booth_id', name='booth_history_old_booth_id_new_booth_id_key'),
    sa.CheckConstraint("change_type = ANY (ARRAY['SAME'::text, 'RENUMBERED'::text, 'RENAMED'::text, 'SHIFTED'::text, 'SPLIT'::text, 'MERGED'::text])", name='booth_history_change_type_check'),
    sa.CheckConstraint('old_booth_id <> new_booth_id', name='booth_history_check'),
    sa.CheckConstraint('match_confidence >= 0::numeric AND match_confidence <= 1::numeric', name='booth_history_match_confidence_check'),
)

class BoothHistory(Base):
    __table__ = BOOTH_HISTORY_TABLE

__all__ = ['POLLING_STATIONS_TABLE', 'PollingStations', 'ELECTION_BOOTHS_TABLE', 'ElectionBooths', 'BOOTH_HISTORY_TABLE', 'BoothHistory']
