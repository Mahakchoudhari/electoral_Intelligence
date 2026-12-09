"""Caller models aligned to the frozen Better NF structural reference."""

import sqlalchemy as sa
from sqlalchemy import BIGINT, SMALLINT, TEXT, TIMESTAMP
from geoalchemy2 import Geometry
from .base import Base


CALL_CENTRE_USER_TABLE = sa.Table(
    'call_centre_user', Base.metadata,
    sa.Column('pid', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('username', TEXT(), nullable=False),
    sa.Column('hashed_password', TEXT(), nullable=False),
    sa.Column('salt', TEXT(), nullable=True),
    sa.Column('role', TEXT(), nullable=False),
    sa.PrimaryKeyConstraint('pid', name='call_centre_user_pkey'),
    sa.UniqueConstraint('username', name='call_centre_user_username_key'),
)

class CallCentreUser(Base):
    __table__ = CALL_CENTRE_USER_TABLE


SAMPARK_SUTRA_TABLE = sa.Table(
    'sampark_sutra', Base.metadata,
    sa.Column('sid', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('ac_no', BIGINT(), nullable=False),
    sa.Column('village_id', BIGINT(), nullable=True),
    sa.Column('ward_id', BIGINT(), nullable=True),
    sa.Column('phone', TEXT(), nullable=True),
    sa.Column('hashed_password', TEXT(), nullable=True),
    sa.Column('salt', TEXT(), nullable=True),
    sa.Column('name', TEXT(), nullable=True),
    sa.Column('fathers_name', TEXT(), nullable=True),
    sa.Column('flag', TEXT(), nullable=True),
    sa.Column('age', SMALLINT(), nullable=True),
    sa.Column('EPIC_ID', TEXT(), nullable=True),
    sa.Column('social_media', TEXT(), nullable=True),
    sa.Column('caste', TEXT(), nullable=True),
    sa.PrimaryKeyConstraint('sid', name='sampark_sutra_pkey'),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='sampark_sutra_ac_no_fkey'),
    sa.ForeignKeyConstraint(['village_id', 'ac_no'], ['villages.village_id', 'villages.ac_no'], name='sampark_sutra_village_id_ac_no_fkey'),
    sa.ForeignKeyConstraint(['ward_id', 'ac_no'], ['urban_wards.ward_id', 'urban_wards.ac_no'], name='sampark_sutra_ward_id_ac_no_fkey'),
)

class SamparkSutra(Base):
    __table__ = SAMPARK_SUTRA_TABLE


CALL_TABLE = sa.Table(
    'call', Base.metadata,
    sa.Column('cid', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('sid', BIGINT(), nullable=True),
    sa.Column('ac_no', BIGINT(), nullable=True),
    sa.Column('village_id', BIGINT(), nullable=True),
    sa.Column('ward_id', BIGINT(), nullable=True),
    sa.Column('caller_pid', BIGINT(), nullable=True),
    sa.Column('summary', TEXT(), nullable=True),
    sa.Column('category', TEXT(), nullable=True),
    sa.Column('location', Geometry(geometry_type='GEOMETRY', srid=-1, spatial_index=False), nullable=True),
    sa.Column('flag', TEXT(), nullable=True),
    sa.Column('created_at', TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=True),
    sa.Column('feedback', TEXT(), nullable=True),
    sa.Column('provider', TEXT(), nullable=True),
    sa.Column('provider_call_id', TEXT(), nullable=True),
    sa.Column('response_status', TEXT(), nullable=True),
    sa.PrimaryKeyConstraint('cid', name='call_pkey'),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='call_ac_no_fkey'),
    sa.ForeignKeyConstraint(['caller_pid'], ['call_centre_user.pid'], name='call_caller_pid_fkey'),
    sa.ForeignKeyConstraint(['sid'], ['sampark_sutra.sid'], name='call_sid_fkey'),
    sa.ForeignKeyConstraint(['village_id', 'ac_no'], ['villages.village_id', 'villages.ac_no'], name='call_village_id_fkey'),
    sa.ForeignKeyConstraint(['ward_id', 'ac_no'], ['urban_wards.ward_id', 'urban_wards.ac_no'], name='call_ward_id_fkey'),
    sa.CheckConstraint('village_id IS NULL AND ward_id IS NULL OR ac_no IS NOT NULL', name='call_locality_ac_required_check'),
    sa.CheckConstraint('village_id IS NULL OR ward_id IS NULL', name='call_one_locality_check'),
)
CALL_TABLE.append_constraint(sa.Index('idx_call_ac', CALL_TABLE.c['ac_no'], unique=False))

class Call(Base):
    __table__ = CALL_TABLE

__all__ = ['CALL_CENTRE_USER_TABLE', 'CallCentreUser', 'SAMPARK_SUTRA_TABLE', 'SamparkSutra', 'CALL_TABLE', 'Call']
