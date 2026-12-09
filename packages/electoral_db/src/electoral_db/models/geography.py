"""Geography models aligned to the frozen Better NF structural reference."""

import sqlalchemy as sa
from sqlalchemy import ARRAY, BIGINT, DOUBLE_PRECISION, INTEGER, TEXT, TIMESTAMP, Text
from sqlalchemy.dialects.postgresql import JSONB
from geoalchemy2 import Geometry
from .base import Base


STATES_TABLE = sa.Table(
    'states', Base.metadata,
    sa.Column('state_code', INTEGER(), nullable=False),
    sa.Column('state_name', TEXT(), nullable=False),
    sa.PrimaryKeyConstraint('state_code', name='states_pkey'),
)

class States(Base):
    __table__ = STATES_TABLE


DISTRICTS_TABLE = sa.Table(
    'districts', Base.metadata,
    sa.Column('district_code', INTEGER(), nullable=False),
    sa.Column('district_lgd', BIGINT(), nullable=True),
    sa.Column('name', TEXT(), nullable=False),
    sa.Column('state_code', INTEGER(), nullable=True),
    sa.Column('gis_boundary', Geometry(geometry_type='GEOMETRY', srid=-1, spatial_index=False), nullable=True),
    sa.Column('source_properties', JSONB(astext_type=Text()), nullable=True),
    sa.PrimaryKeyConstraint('district_code', name='districts_pkey'),
    sa.ForeignKeyConstraint(['state_code'], ['states.state_code'], name='districts_state_code_fkey'),
    sa.UniqueConstraint('district_lgd', name='districts_district_lgd_key'),
)
DISTRICTS_TABLE.append_constraint(sa.Index('idx_district_geometry', DISTRICTS_TABLE.c['gis_boundary'], unique=False, postgresql_using='gist'))

class Districts(Base):
    __table__ = DISTRICTS_TABLE


AC_TABLE = sa.Table(
    'ac', Base.metadata,
    sa.Column('ac_no', BIGINT(), nullable=False),
    sa.Column('name', TEXT(), nullable=False),
    sa.Column('district_code', INTEGER(), nullable=False),
    sa.Column('gis_boundary', Geometry(geometry_type='GEOMETRY', srid=-1, spatial_index=False), nullable=True),
    sa.Column('location', Geometry(geometry_type='GEOMETRY', srid=-1, spatial_index=False), nullable=True),
    sa.Column('geojson_name', TEXT(), nullable=True),
    sa.Column('geojson_properties', JSONB(astext_type=Text()), nullable=True),
    sa.PrimaryKeyConstraint('ac_no', name='ac_pkey'),
    sa.ForeignKeyConstraint(['district_code'], ['districts.district_code'], name='ac_district_code_fkey'),
)
AC_TABLE.append_constraint(sa.Index('idx_ac_district', AC_TABLE.c['district_code'], unique=False))
AC_TABLE.append_constraint(sa.Index('idx_ac_geometry', AC_TABLE.c['gis_boundary'], unique=False, postgresql_using='gist'))

class Ac(Base):
    __table__ = AC_TABLE


VILLAGES_TABLE = sa.Table(
    'villages', Base.metadata,
    sa.Column('village_id', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('ac_no', BIGINT(), nullable=False),
    sa.Column('name', TEXT(), nullable=False),
    sa.Column('village_code', TEXT(), nullable=True),
    sa.Column('village_lgd', BIGINT(), nullable=True),
    sa.Column('habitation_status', TEXT(), nullable=True),
    sa.Column('gis_object', Geometry(geometry_type='GEOMETRY', srid=-1, spatial_index=False), nullable=True),
    sa.Column('location', Geometry(geometry_type='GEOMETRY', srid=-1, spatial_index=False), nullable=True),
    sa.Column('sentiment', TEXT(), nullable=True),
    sa.Column('normalized_name', TEXT(), sa.Computed("upper(btrim(regexp_replace(name, '[[:space:]]+'::text, ' '::text, 'g'::text)))", persisted=True), nullable=True),
    sa.Column('identity_disambiguator', TEXT(), server_default=sa.text("''::text"), nullable=False),
    sa.PrimaryKeyConstraint('village_id', name='villages_pkey'),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='villages_ac_no_fkey'),
    sa.UniqueConstraint('village_code', name='villages_village_code_key'),
    sa.UniqueConstraint('village_id', 'ac_no', name='villages_village_id_ac_no_key'),
)
VILLAGES_TABLE.append_constraint(sa.Index('idx_village_ac', VILLAGES_TABLE.c['ac_no'], unique=False))
VILLAGES_TABLE.append_constraint(sa.Index('idx_village_geometry', VILLAGES_TABLE.c['gis_object'], unique=False, postgresql_using='gist'))
VILLAGES_TABLE.append_constraint(sa.Index('uq_village_identity', VILLAGES_TABLE.c['ac_no'], sa.text("regexp_replace(upper(name), '[^[:alnum:]]'::text, ''::text, 'g'::text)"), sa.text('lower(btrim(identity_disambiguator))'), unique=True))
VILLAGES_TABLE.append_constraint(sa.Index('uq_village_lgd_per_ac', VILLAGES_TABLE.c['ac_no'], VILLAGES_TABLE.c['village_lgd'], unique=True, postgresql_where=sa.text('(village_lgd IS NOT NULL)')))

class Villages(Base):
    __table__ = VILLAGES_TABLE


URBAN_WARDS_TABLE = sa.Table(
    'urban_wards', Base.metadata,
    sa.Column('ward_id', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('ac_no', BIGINT(), nullable=False),
    sa.Column('ward_no', TEXT(), nullable=True),
    sa.Column('ward_name', TEXT(), nullable=False),
    sa.Column('ward_code', TEXT(), nullable=True),
    sa.Column('ward_lgd', BIGINT(), nullable=True),
    sa.Column('municipality', TEXT(), nullable=True),
    sa.Column('gis_boundary', Geometry(geometry_type='GEOMETRY', srid=-1, spatial_index=False), nullable=True),
    sa.Column('location', Geometry(geometry_type='GEOMETRY', srid=-1, spatial_index=False), nullable=True),
    sa.PrimaryKeyConstraint('ward_id', name='urban_wards_pkey'),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='urban_wards_ac_no_fkey'),
    sa.UniqueConstraint('ward_code', name='urban_wards_ward_code_key'),
    sa.UniqueConstraint('ward_id', 'ac_no', name='urban_wards_ward_id_ac_no_key'),
)
URBAN_WARDS_TABLE.append_constraint(sa.Index('idx_ward_ac', URBAN_WARDS_TABLE.c['ac_no'], unique=False))
URBAN_WARDS_TABLE.append_constraint(sa.Index('idx_ward_geometry', URBAN_WARDS_TABLE.c['gis_boundary'], unique=False, postgresql_using='gist'))

class UrbanWards(Base):
    __table__ = URBAN_WARDS_TABLE


VILLAGE_BOUNDARIES_TABLE = sa.Table(
    'village_boundaries', Base.metadata,
    sa.Column('objectid', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('village_id', BIGINT(), nullable=True),
    sa.Column('ac_no', BIGINT(), nullable=True),
    sa.Column('v_lgd', BIGINT(), nullable=True),
    sa.Column('name', TEXT(), nullable=True),
    sa.Column('alternate_name', TEXT(), nullable=True),
    sa.Column('gis_object', Geometry(geometry_type='GEOMETRY', srid=-1, spatial_index=False), nullable=True),
    sa.Column('source_properties', JSONB(astext_type=Text()), nullable=True),
    sa.PrimaryKeyConstraint('objectid', name='village_boundaries_pkey'),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='village_boundaries_ac_no_fkey'),
    sa.ForeignKeyConstraint(['village_id'], ['villages.village_id'], name='village_boundaries_village_id_fkey'),
)
VILLAGE_BOUNDARIES_TABLE.append_constraint(sa.Index('idx_boundary_geometry', VILLAGE_BOUNDARIES_TABLE.c['gis_object'], unique=False, postgresql_using='gist'))

class VillageBoundaries(Base):
    __table__ = VILLAGE_BOUNDARIES_TABLE


VILLAGE_BOUNDARY_CSV_MATCHES_TABLE = sa.Table(
    'village_boundary_csv_matches', Base.metadata,
    sa.Column('boundary_objectid', BIGINT(), nullable=False),
    sa.Column('village_id', BIGINT(), nullable=False),
    sa.Column('source_csv_labels', ARRAY(TEXT()), nullable=True),
    sa.Column('source_election_years', ARRAY(INTEGER()), nullable=True),
    sa.Column('booth_count', BIGINT(), nullable=True),
    sa.Column('result_booth_count', BIGINT(), nullable=True),
    sa.Column('candidate_score', DOUBLE_PRECISION(precision=53), nullable=True),
    sa.Column('candidate_margin', DOUBLE_PRECISION(precision=53), nullable=True),
    sa.Column('review_status', TEXT(), nullable=True),
    sa.Column('updated_at', TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=True),
    sa.PrimaryKeyConstraint('boundary_objectid', 'village_id', name='village_boundary_csv_matches_pkey'),
    sa.ForeignKeyConstraint(['boundary_objectid'], ['village_boundaries.objectid'], name='village_boundary_csv_matches_boundary_objectid_fkey'),
    sa.ForeignKeyConstraint(['village_id'], ['villages.village_id'], name='village_boundary_csv_matches_village_id_fkey'),
)

class VillageBoundaryCsvMatches(Base):
    __table__ = VILLAGE_BOUNDARY_CSV_MATCHES_TABLE


VILLAGE_BOUNDARY_VILLAGE_LINKS_TABLE = sa.Table(
    'village_boundary_village_links', Base.metadata,
    sa.Column('boundary_objectid', BIGINT(), nullable=False),
    sa.Column('village_id', BIGINT(), nullable=False),
    sa.Column('source_csv_labels', ARRAY(TEXT()), nullable=True),
    sa.Column('source_election_years', ARRAY(INTEGER()), nullable=True),
    sa.Column('match_method', TEXT(), nullable=True),
    sa.Column('created_at', TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=True),
    sa.PrimaryKeyConstraint('boundary_objectid', 'village_id', name='village_boundary_village_links_pkey'),
    sa.ForeignKeyConstraint(['boundary_objectid'], ['village_boundaries.objectid'], name='village_boundary_village_links_boundary_objectid_fkey'),
    sa.ForeignKeyConstraint(['village_id'], ['villages.village_id'], name='village_boundary_village_links_village_id_fkey'),
)

class VillageBoundaryVillageLinks(Base):
    __table__ = VILLAGE_BOUNDARY_VILLAGE_LINKS_TABLE

__all__ = ['STATES_TABLE', 'States', 'DISTRICTS_TABLE', 'Districts', 'AC_TABLE', 'Ac', 'VILLAGES_TABLE', 'Villages', 'URBAN_WARDS_TABLE', 'UrbanWards', 'VILLAGE_BOUNDARIES_TABLE', 'VillageBoundaries', 'VILLAGE_BOUNDARY_CSV_MATCHES_TABLE', 'VillageBoundaryCsvMatches', 'VILLAGE_BOUNDARY_VILLAGE_LINKS_TABLE', 'VillageBoundaryVillageLinks']
