"""Application-owned SQLAlchemy metadata frozen from the Phase 1 catalog snapshot.

The legacy public.locality_schema_migrations ledger and PostGIS extension-owned
objects are deliberately excluded from Alembic-managed metadata.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import DeclarativeBase
from geoalchemy2 import Geometry


class Base(DeclarativeBase):
    """Shared declarative base; tables use PostgreSQL's default public schema."""


APP_PUBLIC_TABLE_NAMES = frozenset(('ac', 'booth_locality_assignments', 'booth_results', 'call', 'call_centre_user', 'candidates', 'districts', 'election_booths', 'election_candidates', 'elections', 'import_batches', 'localities', 'locality_aliases', 'locality_boundary_matches', 'locality_boundary_sources', 'locality_schema_migrations', 'parties', 'polling_stations', 'sampark_sutra', 'sampark_sutra_audit_log', 'staging_election_csv', 'village_boundaries', 'village_boundary_csv_match_review', 'village_boundary_village_links', 'villages'))
MANAGED_TABLE_NAMES = frozenset(('ac', 'booth_locality_assignments', 'booth_results', 'call', 'call_centre_user', 'candidates', 'districts', 'election_booths', 'election_candidates', 'elections', 'import_batches', 'localities', 'locality_aliases', 'locality_boundary_matches', 'locality_boundary_sources', 'parties', 'polling_stations', 'sampark_sutra', 'sampark_sutra_audit_log', 'staging_election_csv', 'village_boundaries', 'village_boundary_csv_match_review', 'village_boundary_village_links', 'villages'))
EXCLUDED_PUBLIC_TABLE_NAMES = frozenset({'locality_schema_migrations'})

AC_TABLE = sa.Table(
    'ac', Base.metadata,
    sa.Column('ac_no', sa.BigInteger(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('gis_boundary', Geometry(geometry_type='MULTIPOLYGON', srid=4326, spatial_index=False), nullable=True),
    sa.Column('location', Geometry(geometry_type='POINT', srid=4326, spatial_index=False), nullable=True),
    sa.Column('district_code', sa.Integer(), nullable=True),
    sa.Column('geojson_name', sa.Text(), nullable=True),
    sa.Column('geojson_properties', postgresql.JSONB(), nullable=True),
    sa.ForeignKeyConstraint(['district_code'], ['districts.district_code'], name='ac_district_code_fkey'),
    sa.PrimaryKeyConstraint('ac_no', name='ac_pkey')
)
sa.Index('ac_gis_boundary_gix', AC_TABLE.c['gis_boundary'], unique=False, postgresql_using='gist')
sa.Index('idx_ac_boundary', AC_TABLE.c['gis_boundary'], unique=False, postgresql_using='gist')

BOOTH_LOCALITY_ASSIGNMENTS_TABLE = sa.Table(
    'booth_locality_assignments', Base.metadata,
    sa.Column('booth_id', sa.BigInteger(), nullable=False),
    sa.Column('locality_id', sa.BigInteger(), nullable=True),
    sa.Column('alias_id', sa.BigInteger(), nullable=True),
    sa.Column('verification_status', sa.Text(), nullable=False, server_default=sa.text("'unresolved'::text")),
    sa.Column('assignment_method', sa.Text(), nullable=True),
    sa.Column('evidence', postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    sa.ForeignKeyConstraint(['alias_id'], ['locality_aliases.alias_id'], ondelete='RESTRICT', name='booth_locality_assignments_alias_id_fkey'),
    sa.ForeignKeyConstraint(['booth_id'], ['election_booths.booth_id'], ondelete='RESTRICT', name='booth_locality_assignments_booth_id_fkey'),
    sa.CheckConstraint("(locality_id IS NOT NULL OR alias_id IS NOT NULL OR verification_status = 'unresolved'::text)", name='booth_locality_assignments_check'),
    sa.CheckConstraint("(verification_status <> 'confirmed'::text OR locality_id IS NOT NULL)", name='booth_locality_assignments_check1'),
    sa.ForeignKeyConstraint(['locality_id'], ['localities.locality_id'], ondelete='RESTRICT', name='booth_locality_assignments_locality_id_fkey'),
    sa.PrimaryKeyConstraint('booth_id', name='booth_locality_assignments_pkey'),
    sa.CheckConstraint("(verification_status = ANY (ARRAY['confirmed'::text, 'provisional'::text, 'ambiguous'::text, 'unresolved'::text]))", name='booth_locality_assignments_verification_status_check')
)
sa.Index('booth_locality_assignments_locality_idx', BOOTH_LOCALITY_ASSIGNMENTS_TABLE.c['locality_id'], BOOTH_LOCALITY_ASSIGNMENTS_TABLE.c['verification_status'], unique=False, postgresql_using='btree')

BOOTH_RESULTS_TABLE = sa.Table(
    'booth_results', Base.metadata,
    sa.Column('booth_id', sa.BigInteger(), nullable=False),
    sa.Column('electors', sa.BigInteger(), nullable=True),
    sa.Column('votes_polled', sa.BigInteger(), nullable=True),
    sa.Column('valid_votes', sa.BigInteger(), nullable=True),
    sa.Column('votes_bjp', sa.BigInteger(), nullable=True),
    sa.Column('votes_rld', sa.BigInteger(), nullable=True),
    sa.Column('votes_samajwadi', sa.BigInteger(), nullable=True),
    sa.Column('votes_other_nota', sa.BigInteger(), nullable=True),
    sa.Column('share_bjp', sa.Numeric(7, 4), nullable=True),
    sa.Column('share_rld', sa.Numeric(7, 4), nullable=True),
    sa.Column('votes_bsp', sa.BigInteger(), nullable=True, server_default=sa.text('0')),
    sa.Column('share_bsp', sa.Numeric(), nullable=True),
    sa.Column('votes_inc', sa.BigInteger(), nullable=True, server_default=sa.text('0')),
    sa.Column('share_inc', sa.Numeric(), nullable=True),
    sa.Column('votes_aap', sa.BigInteger(), nullable=True, server_default=sa.text('0')),
    sa.Column('share_aap', sa.Numeric(), nullable=True),
    sa.Column('votes_aimim', sa.BigInteger(), nullable=True, server_default=sa.text('0')),
    sa.Column('share_aimim', sa.Numeric(), nullable=True),
    sa.Column('votes_ind', sa.BigInteger(), nullable=True, server_default=sa.text('0')),
    sa.Column('share_ind', sa.Numeric(), nullable=True),
    sa.Column('votes_nota', sa.BigInteger(), nullable=True, server_default=sa.text('0')),
    sa.Column('share_nota', sa.Numeric(), nullable=True),
    sa.Column('share_samajwadi', sa.Numeric(), nullable=True),
    sa.Column('votes_asp', sa.BigInteger(), nullable=True, server_default=sa.text('0')),
    sa.Column('share_asp', sa.Numeric(), nullable=True),
    sa.ForeignKeyConstraint(['booth_id'], ['election_booths.booth_id'], name='booth_results_booth_id_fkey'),
    sa.CheckConstraint('(electors IS NULL OR electors >= 0)', name='booth_results_electors_check'),
    sa.PrimaryKeyConstraint('booth_id', name='booth_results_pkey'),
    sa.CheckConstraint('(valid_votes IS NULL OR valid_votes >= 0)', name='booth_results_valid_votes_check'),
    sa.CheckConstraint('(votes_bjp IS NULL OR votes_bjp >= 0)', name='booth_results_votes_bjp_check'),
    sa.CheckConstraint('(votes_other_nota IS NULL OR votes_other_nota >= 0)', name='booth_results_votes_other_nota_check'),
    sa.CheckConstraint('(votes_polled IS NULL OR votes_polled >= 0)', name='booth_results_votes_polled_check'),
    sa.CheckConstraint('(votes_rld IS NULL OR votes_rld >= 0)', name='booth_results_votes_rld_check'),
    sa.CheckConstraint('(votes_samajwadi IS NULL OR votes_samajwadi >= 0)', name='booth_results_votes_samajwadi_check')
)

CALL_TABLE = sa.Table(
    'call', Base.metadata,
    sa.Column('cid', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('sid', sa.BigInteger(), nullable=True),
    sa.Column('ac_no', sa.BigInteger(), nullable=False),
    sa.Column('summary', sa.Text(), nullable=True),
    sa.Column('category', sa.Text(), nullable=False, server_default=sa.text("''::text")),
    sa.Column('location', Geometry(geometry_type='POINT', srid=4326, spatial_index=False), nullable=True),
    sa.Column('flag', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    sa.Column('feedback', sa.Text(), nullable=False),
    sa.Column('provider', sa.Text(), nullable=True),
    sa.Column('provider_call_id', sa.Text(), nullable=True),
    sa.Column('village_id', sa.BigInteger(), nullable=True),
    sa.Column('caller_pid', sa.BigInteger(), nullable=True),
    sa.Column('response_status', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['caller_pid'], ['call_centre_user.pid'], name='call_caller_pid_fkey'),
    sa.PrimaryKeyConstraint('cid', name='call_pkey'),
    sa.CheckConstraint("(response_status IS NULL OR (response_status = ANY (ARRAY['NOT RECEIVE'::text, 'CALL BACK'::text, 'DETAIL NOT SHARE'::text, 'EPIC ID NEEDED'::text, 'INVALID NUMBER'::text, 'WRONG NUMBER'::text, 'VERIFIED'::text, 'NOT INTERESTED'::text])))", name='call_response_status_check'),
    sa.ForeignKeyConstraint(['village_id'], ['villages.village_id'], name='call_village_id_fkey'),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='problems_ac_no_fkey'),
    sa.ForeignKeyConstraint(['sid'], ['sampark_sutra.sid'], ondelete='SET NULL', name='problems_sid_fkey')
)
sa.Index('call_area_date_idx', CALL_TABLE.c['ac_no'], CALL_TABLE.c['created_at'].desc(), unique=False, postgresql_using='btree')
sa.Index('call_provider_call_id_key', CALL_TABLE.c['provider'], CALL_TABLE.c['provider_call_id'], unique=True, postgresql_using='btree', postgresql_where=sa.text('(provider_call_id IS NOT NULL)'))
sa.Index('call_village_date_idx', CALL_TABLE.c['village_id'], CALL_TABLE.c['created_at'].desc(), unique=False, postgresql_using='btree', postgresql_where=sa.text('(village_id IS NOT NULL)'))
sa.Index('idx_call_caller_created_at', CALL_TABLE.c['caller_pid'], CALL_TABLE.c['created_at'].desc(), unique=False, postgresql_using='btree', postgresql_where=sa.text('(caller_pid IS NOT NULL)'))
sa.Index('idx_call_response_status', CALL_TABLE.c['response_status'], unique=False, postgresql_using='btree', postgresql_where=sa.text('(response_status IS NOT NULL)'))
sa.Index('idx_call_sid_created_at', CALL_TABLE.c['sid'], CALL_TABLE.c['created_at'].desc(), CALL_TABLE.c['cid'].desc(), unique=False, postgresql_using='btree')
sa.Index('idx_problems_ac', CALL_TABLE.c['ac_no'], unique=False, postgresql_using='btree')
sa.Index('idx_problems_location', CALL_TABLE.c['location'], unique=False, postgresql_using='gist')

CALL_CENTRE_USER_TABLE = sa.Table(
    'call_centre_user', Base.metadata,
    sa.Column('pid', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('username', sa.Text(), nullable=True),
    sa.Column('hashed_password', sa.Text(), nullable=True),
    sa.Column('salt', sa.Text(), nullable=True),
    sa.Column('role', sa.Text(), nullable=False, server_default=sa.text("'caller'::text")),
    sa.PrimaryKeyConstraint('pid', name='call_centre_user_pkey'),
    sa.CheckConstraint("(role = ANY (ARRAY['caller'::text, 'admin'::text]))", name='call_centre_user_role_check'),
    sa.UniqueConstraint('username', name='call_centre_user_username_key')
)

CANDIDATES_TABLE = sa.Table(
    'candidates', Base.metadata,
    sa.Column('candidate_id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('party_id', sa.BigInteger(), nullable=True),
    sa.ForeignKeyConstraint(['party_id'], ['parties.party_id'], name='candidates_party_id_fkey'),
    sa.PrimaryKeyConstraint('candidate_id', name='candidates_pkey')
)

DISTRICTS_TABLE = sa.Table(
    'districts', Base.metadata,
    sa.Column('district_code', sa.Integer(), nullable=False),
    sa.Column('district_lgd', sa.BigInteger(), nullable=True),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('state_code', sa.Text(), nullable=True),
    sa.Column('state_name', sa.Text(), nullable=True),
    sa.Column('gis_boundary', Geometry(geometry_type='MULTIPOLYGON', srid=4326, spatial_index=False), nullable=False),
    sa.Column('source_properties', postgresql.JSONB(), nullable=False),
    sa.UniqueConstraint('district_lgd', name='districts_district_lgd_key'),
    sa.PrimaryKeyConstraint('district_code', name='districts_pkey')
)
sa.Index('districts_gis_boundary_gix', DISTRICTS_TABLE.c['gis_boundary'], unique=False, postgresql_using='gist')

ELECTION_BOOTHS_TABLE = sa.Table(
    'election_booths', Base.metadata,
    sa.Column('booth_id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('election_id', sa.BigInteger(), nullable=False),
    sa.Column('ac_no', sa.BigInteger(), nullable=False),
    sa.Column('booth_no', sa.Text(), nullable=False),
    sa.Column('ps_id', sa.BigInteger(), nullable=True),
    sa.Column('village_id', sa.BigInteger(), nullable=True),
    sa.Column('source_file', sa.Text(), nullable=True),
    sa.Column('source_line', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='election_booths_ac_no_fkey'),
    sa.ForeignKeyConstraint(['election_id'], ['elections.election_id'], name='election_booths_election_id_fkey'),
    sa.PrimaryKeyConstraint('booth_id', name='election_booths_pkey'),
    sa.ForeignKeyConstraint(['ps_id'], ['polling_stations.ps_id'], name='election_booths_ps_id_fkey'),
    sa.ForeignKeyConstraint(['village_id'], ['villages.village_id'], name='election_booths_village_id_fkey')
)
sa.Index('idx_booths_election_ac', ELECTION_BOOTHS_TABLE.c['election_id'], ELECTION_BOOTHS_TABLE.c['ac_no'], unique=False, postgresql_using='btree')
sa.Index('uq_election_booth_source_row', ELECTION_BOOTHS_TABLE.c['election_id'], ELECTION_BOOTHS_TABLE.c['ac_no'], ELECTION_BOOTHS_TABLE.c['source_file'], ELECTION_BOOTHS_TABLE.c['source_line'], unique=True, postgresql_using='btree', postgresql_where=sa.text('((source_file IS NOT NULL) AND (source_line IS NOT NULL))'))

ELECTION_CANDIDATES_TABLE = sa.Table(
    'election_candidates', Base.metadata,
    sa.Column('election_id', sa.BigInteger(), nullable=False),
    sa.Column('ac_no', sa.BigInteger(), nullable=False),
    sa.Column('candidate_id', sa.BigInteger(), nullable=False),
    sa.Column('votes_received', sa.BigInteger(), nullable=True),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='election_candidates_ac_no_fkey'),
    sa.ForeignKeyConstraint(['candidate_id'], ['candidates.candidate_id'], name='election_candidates_candidate_id_fkey'),
    sa.ForeignKeyConstraint(['election_id'], ['elections.election_id'], name='election_candidates_election_id_fkey'),
    sa.PrimaryKeyConstraint('election_id', 'ac_no', 'candidate_id', name='election_candidates_pkey'),
    sa.CheckConstraint('(votes_received IS NULL OR votes_received >= 0)', name='election_candidates_votes_received_check')
)

ELECTIONS_TABLE = sa.Table(
    'elections', Base.metadata,
    sa.Column('election_id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('election_year', sa.Integer(), nullable=False),
    sa.Column('election_type', sa.Text(), nullable=False, server_default=sa.text("'assembly'::text")),
    sa.Column('election_name', sa.Text(), nullable=True),
    sa.UniqueConstraint('election_year', 'election_type', name='elections_election_year_election_type_key'),
    sa.PrimaryKeyConstraint('election_id', name='elections_pkey')
)

IMPORT_BATCHES_TABLE = sa.Table(
    'import_batches', Base.metadata,
    sa.Column('batch_id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('election_id', sa.BigInteger(), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    sa.Column('status', sa.Text(), nullable=False, server_default=sa.text("'loading'::text")),
    sa.ForeignKeyConstraint(['election_id'], ['elections.election_id'], name='import_batches_election_id_fkey'),
    sa.PrimaryKeyConstraint('batch_id', name='import_batches_pkey'),
    sa.CheckConstraint("(status = ANY (ARRAY['loading'::text, 'validated'::text, 'completed'::text, 'failed'::text]))", name='import_batches_status_check')
)

LOCALITIES_TABLE = sa.Table(
    'localities', Base.metadata,
    sa.Column('locality_id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('ac_no', sa.BigInteger(), nullable=False),
    sa.Column('legacy_village_id', sa.BigInteger(), nullable=True),
    sa.Column('locality_type', sa.Text(), nullable=True),
    sa.Column('canonical_name', sa.Text(), nullable=False),
    sa.Column('resolution_status', sa.Text(), nullable=False, server_default=sa.text("'legacy_unverified'::text")),
    sa.Column('source_system', sa.Text(), nullable=True),
    sa.Column('source_key', sa.Text(), nullable=True),
    sa.Column('provenance', postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], ondelete='RESTRICT', name='localities_ac_no_fkey'),
    sa.CheckConstraint('((source_system IS NULL) = (source_key IS NULL))', name='localities_check'),
    sa.ForeignKeyConstraint(['legacy_village_id'], ['villages.village_id'], ondelete='RESTRICT', name='localities_legacy_village_id_fkey'),
    sa.UniqueConstraint('legacy_village_id', name='localities_legacy_village_id_key'),
    sa.CheckConstraint("(locality_type = ANY (ARRAY['village'::text, 'ward'::text, 'town'::text]))", name='localities_locality_type_check'),
    sa.PrimaryKeyConstraint('locality_id', name='localities_pkey'),
    sa.CheckConstraint("(resolution_status = ANY (ARRAY['confirmed'::text, 'provisional'::text, 'ambiguous'::text, 'unresolved'::text, 'legacy_unverified'::text]))", name='localities_resolution_status_check'),
    sa.UniqueConstraint('source_system', 'source_key', name='localities_source_system_source_key_key')
)
sa.Index('localities_ac_type_status_idx', LOCALITIES_TABLE.c['ac_no'], LOCALITIES_TABLE.c['locality_type'], LOCALITIES_TABLE.c['resolution_status'], unique=False, postgresql_using='btree')
sa.Index('localities_name_idx', sa.func.lower(LOCALITIES_TABLE.c['canonical_name']), unique=False, postgresql_using='btree')

LOCALITY_ALIASES_TABLE = sa.Table(
    'locality_aliases', Base.metadata,
    sa.Column('alias_id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('ac_no', sa.BigInteger(), nullable=False),
    sa.Column('locality_id', sa.BigInteger(), nullable=True),
    sa.Column('raw_name', sa.Text(), nullable=False),
    sa.Column('source_system', sa.Text(), nullable=False),
    sa.Column('source_key', sa.Text(), nullable=False),
    sa.Column('village_code', sa.Text(), nullable=True),
    sa.Column('booth_no', sa.Text(), nullable=True),
    sa.Column('election_year', sa.Integer(), nullable=True),
    sa.Column('source_file', sa.Text(), nullable=True),
    sa.Column('evidence', postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column('verification_status', sa.Text(), nullable=False, server_default=sa.text("'unresolved'::text")),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], ondelete='RESTRICT', name='locality_aliases_ac_no_fkey'),
    sa.ForeignKeyConstraint(['locality_id'], ['localities.locality_id'], ondelete='RESTRICT', name='locality_aliases_locality_id_fkey'),
    sa.PrimaryKeyConstraint('alias_id', name='locality_aliases_pkey'),
    sa.UniqueConstraint('source_system', 'source_key', name='locality_aliases_source_system_source_key_key'),
    sa.CheckConstraint("(verification_status = ANY (ARRAY['confirmed'::text, 'provisional'::text, 'ambiguous'::text, 'unresolved'::text]))", name='locality_aliases_verification_status_check')
)
sa.Index('locality_aliases_ac_raw_idx', LOCALITY_ALIASES_TABLE.c['ac_no'], sa.func.lower(LOCALITY_ALIASES_TABLE.c['raw_name']), unique=False, postgresql_using='btree')
sa.Index('locality_aliases_locality_idx', LOCALITY_ALIASES_TABLE.c['locality_id'], unique=False, postgresql_using='btree')

LOCALITY_BOUNDARY_MATCHES_TABLE = sa.Table(
    'locality_boundary_matches', Base.metadata,
    sa.Column('boundary_match_id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('locality_id', sa.BigInteger(), nullable=True),
    sa.Column('alias_id', sa.BigInteger(), nullable=True),
    sa.Column('boundary_source_id', sa.BigInteger(), nullable=False),
    sa.Column('ac_no', sa.BigInteger(), nullable=False),
    sa.Column('candidate_rank', sa.Integer(), nullable=True),
    sa.Column('match_method', sa.Text(), nullable=False),
    sa.Column('similarity_score', sa.Double(), nullable=True),
    sa.Column('ac_overlap_fraction', sa.Double(), nullable=True),
    sa.Column('verification_status', sa.Text(), nullable=False, server_default=sa.text("'provisional'::text")),
    sa.Column('evidence', postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column('ac_clipped_geom', Geometry(geometry_type='MULTIPOLYGON', srid=4326, spatial_index=False), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], ondelete='RESTRICT', name='locality_boundary_matches_ac_no_fkey'),
    sa.CheckConstraint('(ac_overlap_fraction >= 0::double precision AND ac_overlap_fraction <= 1::double precision)', name='locality_boundary_matches_ac_overlap_fraction_check'),
    sa.ForeignKeyConstraint(['alias_id'], ['locality_aliases.alias_id'], ondelete='RESTRICT', name='locality_boundary_matches_alias_id_fkey'),
    sa.ForeignKeyConstraint(['boundary_source_id'], ['locality_boundary_sources.boundary_source_id'], ondelete='RESTRICT', name='locality_boundary_matches_boundary_source_id_fkey'),
    sa.CheckConstraint('(locality_id IS NOT NULL OR alias_id IS NOT NULL)', name='locality_boundary_matches_check'),
    sa.UniqueConstraint('locality_id', 'boundary_source_id', 'ac_no', 'match_method', name='locality_boundary_matches_locality_id_boundary_source_id_ac_key'),
    sa.ForeignKeyConstraint(['locality_id'], ['localities.locality_id'], ondelete='RESTRICT', name='locality_boundary_matches_locality_id_fkey'),
    sa.PrimaryKeyConstraint('boundary_match_id', name='locality_boundary_matches_pkey'),
    sa.CheckConstraint('(similarity_score >= 0::double precision AND similarity_score <= 1::double precision)', name='locality_boundary_matches_similarity_score_check'),
    sa.CheckConstraint("(verification_status = ANY (ARRAY['confirmed'::text, 'provisional'::text, 'ambiguous'::text, 'rejected'::text, 'unresolved'::text]))", name='locality_boundary_matches_verification_status_check')
)
sa.Index('locality_boundary_matches_ac_idx', LOCALITY_BOUNDARY_MATCHES_TABLE.c['ac_no'], LOCALITY_BOUNDARY_MATCHES_TABLE.c['verification_status'], unique=False, postgresql_using='btree')
sa.Index('locality_boundary_matches_clip_gix', LOCALITY_BOUNDARY_MATCHES_TABLE.c['ac_clipped_geom'], unique=False, postgresql_using='gist')
sa.Index('locality_boundary_matches_locality_idx', LOCALITY_BOUNDARY_MATCHES_TABLE.c['locality_id'], LOCALITY_BOUNDARY_MATCHES_TABLE.c['verification_status'], unique=False, postgresql_using='btree')

LOCALITY_BOUNDARY_SOURCES_TABLE = sa.Table(
    'locality_boundary_sources', Base.metadata,
    sa.Column('boundary_source_id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('source_dataset', sa.Text(), nullable=False),
    sa.Column('source_layer', sa.Text(), nullable=False),
    sa.Column('source_feature_id', sa.Text(), nullable=False),
    sa.Column('source_district', sa.Text(), nullable=True),
    sa.Column('source_dist_lgd', sa.Text(), nullable=True),
    sa.Column('source_name', sa.Text(), nullable=True),
    sa.Column('source_village_lgd', sa.Text(), nullable=True),
    sa.Column('source_category', sa.Text(), nullable=True),
    sa.Column('geometry_status', sa.Text(), nullable=False),
    sa.Column('source_crs', sa.Text(), nullable=True),
    sa.Column('source_properties', postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column('geom', Geometry(geometry_type='MULTIPOLYGON', srid=4326, spatial_index=False), nullable=True),
    sa.Column('imported_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    sa.CheckConstraint("(geometry_status = ANY (ARRAY['valid'::text, 'invalid'::text, 'empty'::text, 'missing'::text]))", name='locality_boundary_sources_geometry_status_check'),
    sa.PrimaryKeyConstraint('boundary_source_id', name='locality_boundary_sources_pkey'),
    sa.UniqueConstraint('source_dataset', 'source_layer', 'source_feature_id', name='locality_boundary_sources_source_dataset_source_layer_sourc_key')
)
sa.Index('locality_boundary_sources_geom_gix', LOCALITY_BOUNDARY_SOURCES_TABLE.c['geom'], unique=False, postgresql_using='gist')
sa.Index('locality_boundary_sources_name_idx', sa.func.lower(LOCALITY_BOUNDARY_SOURCES_TABLE.c['source_name']), unique=False, postgresql_using='btree')

PARTIES_TABLE = sa.Table(
    'parties', Base.metadata,
    sa.Column('party_id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('abbreviation', sa.Text(), nullable=True),
    sa.UniqueConstraint('abbreviation', name='parties_abbreviation_key'),
    sa.UniqueConstraint('name', name='parties_name_key'),
    sa.PrimaryKeyConstraint('party_id', name='parties_pkey')
)

POLLING_STATIONS_TABLE = sa.Table(
    'polling_stations', Base.metadata,
    sa.Column('ps_id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('ac_no', sa.BigInteger(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('location', Geometry(geometry_type='POINT', srid=4326, spatial_index=False), nullable=True),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='polling_stations_ac_no_fkey'),
    sa.PrimaryKeyConstraint('ps_id', name='polling_stations_pkey'),
    sa.UniqueConstraint('ac_no', 'name', name='uq_polling_station_ac_name')
)
sa.Index('idx_stations_ac', POLLING_STATIONS_TABLE.c['ac_no'], unique=False, postgresql_using='btree')

SAMPARK_SUTRA_TABLE = sa.Table(
    'sampark_sutra', Base.metadata,
    sa.Column('sid', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('ac_no', sa.BigInteger(), nullable=True),
    sa.Column('phone', sa.Text(), nullable=True),
    sa.Column('hashed_password', sa.Text(), nullable=True),
    sa.Column('salt', sa.Text(), nullable=True),
    sa.Column('name', sa.Text(), nullable=True),
    sa.Column('flag', sa.Text(), nullable=True),
    sa.Column('village_id', sa.BigInteger(), nullable=True),
    sa.Column('fathers_name', sa.Text(), nullable=True),
    sa.Column('age', sa.SmallInteger(), nullable=True),
    sa.Column('EPIC_ID', sa.Text(), nullable=True),
    sa.Column('social_media', sa.Text(), nullable=True),
    sa.Column('caste', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='sampark_sutra_ac_no_fkey'),
    sa.UniqueConstraint('phone', name='sampark_sutra_phone_key'),
    sa.PrimaryKeyConstraint('sid', name='sampark_sutra_pkey'),
    sa.ForeignKeyConstraint(['village_id'], ['villages.village_id'], name='village_id')
)

SAMPARK_SUTRA_AUDIT_LOG_TABLE = sa.Table(
    'sampark_sutra_audit_log', Base.metadata,
    # PostgreSQL owns the BIGSERIAL sequence; SQLAlchemy models its PK behavior
    # as autoincrement instead of duplicating the reflected nextval default.
    sa.Column('log_id', sa.BigInteger(), nullable=False, autoincrement=True),
    sa.Column('sid', sa.BigInteger(), nullable=True),
    sa.Column('action', sa.Text(), nullable=False),
    sa.Column('caller_pid', sa.BigInteger(), nullable=True),
    sa.Column('username', sa.Text(), nullable=True),
    sa.Column('contact_name', sa.Text(), nullable=True),
    sa.Column('contact_phone', sa.Text(), nullable=True),
    sa.Column('ac_no', sa.BigInteger(), nullable=True),
    sa.Column('village_id', sa.BigInteger(), nullable=True),
    sa.Column('details', postgresql.JSONB(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text("timezone('utc'::text, now())")),
    sa.PrimaryKeyConstraint('log_id', name='sampark_sutra_audit_log_pkey')
)
sa.Index('idx_ss_audit_action', SAMPARK_SUTRA_AUDIT_LOG_TABLE.c['action'], unique=False, postgresql_using='btree')
sa.Index('idx_ss_audit_created', SAMPARK_SUTRA_AUDIT_LOG_TABLE.c['created_at'].desc(), unique=False, postgresql_using='btree')
sa.Index('idx_ss_audit_sid', SAMPARK_SUTRA_AUDIT_LOG_TABLE.c['sid'], unique=False, postgresql_using='btree')

STAGING_ELECTION_CSV_TABLE = sa.Table(
    'staging_election_csv', Base.metadata,
    sa.Column('staging_id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('batch_id', sa.BigInteger(), nullable=False),
    sa.Column('source_file', sa.Text(), nullable=False),
    sa.Column('ac_no', sa.Text(), nullable=True),
    sa.Column('ac_name', sa.Text(), nullable=True),
    sa.Column('booth_no', sa.Text(), nullable=True),
    sa.Column('village', sa.Text(), nullable=True),
    sa.Column('station_name_raw', sa.Text(), nullable=True),
    sa.Column('station_name_norm', sa.Text(), nullable=True),
    sa.Column('village_confidence', sa.Text(), nullable=True),
    sa.Column('electors', sa.Text(), nullable=True),
    sa.Column('votes_polled', sa.Text(), nullable=True),
    sa.Column('valid_votes', sa.Text(), nullable=True),
    sa.Column('votes_bjp', sa.Text(), nullable=True),
    sa.Column('votes_rld', sa.Text(), nullable=True),
    sa.Column('votes_itemised', sa.Text(), nullable=True),
    sa.Column('votes_other_nota', sa.Text(), nullable=True),
    sa.Column('share_bjp', sa.Text(), nullable=True),
    sa.Column('share_rld', sa.Text(), nullable=True),
    sa.Column('source_line', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['batch_id'], ['import_batches.batch_id'], name='staging_election_csv_batch_id_fkey'),
    sa.PrimaryKeyConstraint('staging_id', name='staging_election_csv_pkey')
)

VILLAGE_BOUNDARIES_TABLE = sa.Table(
    'village_boundaries', Base.metadata,
    sa.Column('objectid', sa.BigInteger(), nullable=False),
    sa.Column('village_id', sa.BigInteger(), nullable=True),
    sa.Column('ac_no', sa.BigInteger(), nullable=False),
    sa.Column('district_code', sa.Integer(), nullable=False),
    sa.Column('vil_lgd', sa.BigInteger(), nullable=True),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('alternate_name', sa.Text(), nullable=True),
    sa.Column('gis_object', Geometry(geometry_type='MULTIPOLYGON', srid=4326, spatial_index=False), nullable=False),
    sa.Column('source_properties', postgresql.JSONB(), nullable=False),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='village_boundaries_ac_no_fkey'),
    sa.ForeignKeyConstraint(['district_code'], ['districts.district_code'], name='village_boundaries_district_code_fkey'),
    sa.PrimaryKeyConstraint('objectid', name='village_boundaries_pkey'),
    sa.ForeignKeyConstraint(['village_id'], ['villages.village_id'], name='village_boundaries_village_id_fkey')
)
sa.Index('village_boundaries_ac_no_idx', VILLAGE_BOUNDARIES_TABLE.c['ac_no'], unique=False, postgresql_using='btree')
sa.Index('village_boundaries_district_code_idx', VILLAGE_BOUNDARIES_TABLE.c['district_code'], unique=False, postgresql_using='btree')
sa.Index('village_boundaries_gis_object_gix', VILLAGE_BOUNDARIES_TABLE.c['gis_object'], unique=False, postgresql_using='gist')

VILLAGE_BOUNDARY_CSV_MATCH_REVIEW_TABLE = sa.Table(
    'village_boundary_csv_match_review', Base.metadata,
    sa.Column('boundary_objectid', sa.BigInteger(), nullable=False),
    sa.Column('village_id', sa.BigInteger(), nullable=False),
    sa.Column('ac_no', sa.BigInteger(), nullable=False),
    sa.Column('boundary_name', sa.Text(), nullable=False),
    sa.Column('alternate_name', sa.Text(), nullable=True),
    sa.Column('vil_lgd', sa.BigInteger(), nullable=True),
    sa.Column('source_csv_labels', postgresql.ARRAY(sa.Text()), nullable=False, server_default=sa.text("'{}'::text[]")),
    sa.Column('source_election_years', postgresql.ARRAY(sa.Integer()), nullable=False, server_default=sa.text("'{}'::integer[]")),
    sa.Column('booth_count', sa.BigInteger(), nullable=False, server_default=sa.text('0')),
    sa.Column('result_booth_count', sa.BigInteger(), nullable=False, server_default=sa.text('0')),
    sa.Column('candidate_score', sa.REAL(), nullable=False),
    sa.Column('candidate_margin', sa.REAL(), nullable=False),
    sa.Column('review_status', sa.Text(), nullable=False, server_default=sa.text("'pending'::text")),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    sa.ForeignKeyConstraint(['boundary_objectid'], ['village_boundaries.objectid'], ondelete='CASCADE', name='village_boundary_csv_match_review_boundary_objectid_fkey'),
    sa.PrimaryKeyConstraint('boundary_objectid', 'village_id', name='village_boundary_csv_match_review_pkey'),
    sa.ForeignKeyConstraint(['village_id'], ['villages.village_id'], ondelete='CASCADE', name='village_boundary_csv_match_review_village_id_fkey')
)

VILLAGE_BOUNDARY_VILLAGE_LINKS_TABLE = sa.Table(
    'village_boundary_village_links', Base.metadata,
    sa.Column('boundary_objectid', sa.BigInteger(), nullable=False),
    sa.Column('village_id', sa.BigInteger(), nullable=False),
    sa.Column('source_csv_labels', postgresql.ARRAY(sa.Text()), nullable=False, server_default=sa.text("'{}'::text[]")),
    sa.Column('source_election_years', postgresql.ARRAY(sa.Integer()), nullable=False, server_default=sa.text("'{}'::integer[]")),
    sa.Column('match_method', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    sa.ForeignKeyConstraint(['boundary_objectid'], ['village_boundaries.objectid'], ondelete='CASCADE', name='village_boundary_village_links_boundary_objectid_fkey'),
    sa.PrimaryKeyConstraint('boundary_objectid', 'village_id', name='village_boundary_village_links_pkey'),
    sa.ForeignKeyConstraint(['village_id'], ['villages.village_id'], ondelete='CASCADE', name='village_boundary_village_links_village_id_fkey')
)
sa.Index('idx_village_boundary_village_links_village', VILLAGE_BOUNDARY_VILLAGE_LINKS_TABLE.c['village_id'], unique=False, postgresql_using='btree')

VILLAGES_TABLE = sa.Table(
    'villages', Base.metadata,
    sa.Column('village_id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('ac_no', sa.BigInteger(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('gis_object', Geometry(geometry_type='MULTIPOLYGON', srid=4326, spatial_index=False), nullable=True),
    sa.Column('sentiment', sa.Text(), nullable=True),
    sa.Column('village_code', sa.Text(), nullable=True),
    sa.Column('location', Geometry(geometry_type='POINT', srid=4326, spatial_index=False), nullable=True),
    sa.UniqueConstraint('ac_no', 'name', name='uq_village_ac_name'),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='villages_ac_no_fkey'),
    sa.PrimaryKeyConstraint('village_id', name='villages_pkey')
)
sa.Index('idx_villages_ac', VILLAGES_TABLE.c['ac_no'], unique=False, postgresql_using='btree')
sa.Index('idx_villages_geometry', VILLAGES_TABLE.c['gis_object'], unique=False, postgresql_using='gist')
sa.Index('idx_villages_location', VILLAGES_TABLE.c['location'], unique=False, postgresql_using='gist')
sa.Index('uq_villages_village_code', VILLAGES_TABLE.c['village_code'], unique=True, postgresql_using='btree', postgresql_where=sa.text('(village_code IS NOT NULL)'))

# ORM classes bind directly to the same Table objects used by Alembic metadata.
class Ac(Base):
    __table__ = Base.metadata.tables['ac']

class BoothLocalityAssignments(Base):
    __table__ = Base.metadata.tables['booth_locality_assignments']

class BoothResults(Base):
    __table__ = Base.metadata.tables['booth_results']

class Call(Base):
    __table__ = Base.metadata.tables['call']

class CallCentreUser(Base):
    __table__ = Base.metadata.tables['call_centre_user']

class Candidates(Base):
    __table__ = Base.metadata.tables['candidates']

class Districts(Base):
    __table__ = Base.metadata.tables['districts']

class ElectionBooths(Base):
    __table__ = Base.metadata.tables['election_booths']

class ElectionCandidates(Base):
    __table__ = Base.metadata.tables['election_candidates']

class Elections(Base):
    __table__ = Base.metadata.tables['elections']

class ImportBatches(Base):
    __table__ = Base.metadata.tables['import_batches']

class Localities(Base):
    __table__ = Base.metadata.tables['localities']

class LocalityAliases(Base):
    __table__ = Base.metadata.tables['locality_aliases']

class LocalityBoundaryMatches(Base):
    __table__ = Base.metadata.tables['locality_boundary_matches']

class LocalityBoundarySources(Base):
    __table__ = Base.metadata.tables['locality_boundary_sources']

class Parties(Base):
    __table__ = Base.metadata.tables['parties']

class PollingStations(Base):
    __table__ = Base.metadata.tables['polling_stations']

class SamparkSutra(Base):
    __table__ = Base.metadata.tables['sampark_sutra']

class SamparkSutraAuditLog(Base):
    __table__ = Base.metadata.tables['sampark_sutra_audit_log']

class StagingElectionCsv(Base):
    __table__ = Base.metadata.tables['staging_election_csv']

class VillageBoundaries(Base):
    __table__ = Base.metadata.tables['village_boundaries']

class VillageBoundaryCsvMatchReview(Base):
    __table__ = Base.metadata.tables['village_boundary_csv_match_review']

class VillageBoundaryVillageLinks(Base):
    __table__ = Base.metadata.tables['village_boundary_village_links']

class Villages(Base):
    __table__ = Base.metadata.tables['villages']

__all__ = ['Base', 'APP_PUBLIC_TABLE_NAMES', 'MANAGED_TABLE_NAMES', 'EXCLUDED_PUBLIC_TABLE_NAMES', 'Ac', 'BoothLocalityAssignments', 'BoothResults', 'Call', 'CallCentreUser', 'Candidates', 'Districts', 'ElectionBooths', 'ElectionCandidates', 'Elections', 'ImportBatches', 'Localities', 'LocalityAliases', 'LocalityBoundaryMatches', 'LocalityBoundarySources', 'Parties', 'PollingStations', 'SamparkSutra', 'SamparkSutraAuditLog', 'StagingElectionCsv', 'VillageBoundaries', 'VillageBoundaryCsvMatchReview', 'VillageBoundaryVillageLinks', 'Villages']
