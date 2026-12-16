"""Frozen legacy catalog, captured 2026-12-10; no database access at import."""
import sqlalchemy as sa
from sqlalchemy import *
from sqlalchemy.dialects.postgresql import *
from geoalchemy2 import Geometry
metadata = sa.MetaData()

CALL_CENTRE_USER_TABLE = sa.Table('call_centre_user', metadata,
    sa.Column('pid', BIGINT(), sa.Identity(always=True, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('username', TEXT(), nullable=True),
    sa.Column('hashed_password', TEXT(), nullable=True),
    sa.Column('salt', TEXT(), nullable=True),
    sa.Column('role', TEXT(), server_default=sa.text("'caller'::text"), nullable=False),
    sa.PrimaryKeyConstraint('pid', name='call_centre_user_pkey'),
    sa.UniqueConstraint('username', name='call_centre_user_username_key'),
    sa.CheckConstraint("role = ANY (ARRAY['caller'::text, 'admin'::text])", name='call_centre_user_role_check'),
)

DISTRICTS_TABLE = sa.Table('districts', metadata,
    sa.Column('district_code', INTEGER(), nullable=False),
    sa.Column('district_lgd', BIGINT(), nullable=True),
    sa.Column('name', TEXT(), nullable=False),
    sa.Column('state_code', TEXT(), nullable=True),
    sa.Column('state_name', TEXT(), nullable=True),
    sa.Column('gis_boundary', Geometry(geometry_type='MULTIPOLYGON', srid=4326, dimension=2, spatial_index=False), nullable=False),
    sa.Column('source_properties', JSONB(astext_type=Text()), nullable=False),
    sa.PrimaryKeyConstraint('district_code', name='districts_pkey'),
    sa.UniqueConstraint('district_lgd', name='districts_district_lgd_key'),
)
sa.Index('districts_gis_boundary_gix', DISTRICTS_TABLE.c['gis_boundary'], unique=False, postgresql_using='gist')

ELECTIONS_TABLE = sa.Table('elections', metadata,
    sa.Column('election_id', BIGINT(), sa.Identity(always=True, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('election_year', INTEGER(), nullable=False),
    sa.Column('election_type', TEXT(), server_default=sa.text("'assembly'::text"), nullable=False),
    sa.Column('election_name', TEXT(), nullable=True),
    sa.PrimaryKeyConstraint('election_id', name='elections_pkey'),
    sa.UniqueConstraint('election_year', 'election_type', name='elections_election_year_election_type_key'),
)

PARTIES_TABLE = sa.Table('parties', metadata,
    sa.Column('party_id', BIGINT(), sa.Identity(always=True, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('name', TEXT(), nullable=False),
    sa.Column('abbreviation', TEXT(), nullable=True),
    sa.PrimaryKeyConstraint('party_id', name='parties_pkey'),
    sa.UniqueConstraint('abbreviation', name='parties_abbreviation_key'),
    sa.UniqueConstraint('name', name='parties_name_key'),
)

SAMPARK_SUTRA_AUDIT_LOG_TABLE = sa.Table('sampark_sutra_audit_log', metadata,
    sa.Column('log_id', BIGINT(), server_default=sa.text("nextval('sampark_sutra_audit_log_log_id_seq'::regclass)"), autoincrement=True, nullable=False),
    sa.Column('sid', BIGINT(), nullable=True),
    sa.Column('action', TEXT(), nullable=False),
    sa.Column('caller_pid', BIGINT(), nullable=True),
    sa.Column('username', TEXT(), nullable=True),
    sa.Column('contact_name', TEXT(), nullable=True),
    sa.Column('contact_phone', TEXT(), nullable=True),
    sa.Column('ac_no', BIGINT(), nullable=True),
    sa.Column('village_id', BIGINT(), nullable=True),
    sa.Column('details', JSONB(astext_type=Text()), nullable=True),
    sa.Column('created_at', TIMESTAMP(timezone=True), server_default=sa.text("timezone('utc'::text, now())"), nullable=False),
    sa.PrimaryKeyConstraint('log_id', name='sampark_sutra_audit_log_pkey'),
)
sa.Index('idx_ss_audit_action', SAMPARK_SUTRA_AUDIT_LOG_TABLE.c['action'], unique=False)
sa.Index('idx_ss_audit_created', SAMPARK_SUTRA_AUDIT_LOG_TABLE.c['created_at'].desc(), unique=False)
sa.Index('idx_ss_audit_sid', SAMPARK_SUTRA_AUDIT_LOG_TABLE.c['sid'], unique=False)

AC_TABLE = sa.Table('ac', metadata,
    sa.Column('ac_no', BIGINT(), nullable=False),
    sa.Column('name', TEXT(), nullable=False),
    sa.Column('gis_boundary', Geometry(geometry_type='MULTIPOLYGON', srid=4326, dimension=2, spatial_index=False), nullable=True),
    sa.Column('location', Geometry(geometry_type='POINT', srid=4326, dimension=2, spatial_index=False), nullable=True),
    sa.Column('district_code', INTEGER(), nullable=True),
    sa.Column('geojson_name', TEXT(), nullable=True),
    sa.Column('geojson_properties', JSONB(astext_type=Text()), nullable=True),
    sa.PrimaryKeyConstraint('ac_no', name='ac_pkey'),
    sa.ForeignKeyConstraint(['district_code'], ['districts.district_code'], name='ac_district_code_fkey', ),
)
sa.Index('ac_gis_boundary_gix', AC_TABLE.c['gis_boundary'], unique=False, postgresql_using='gist')
sa.Index('idx_ac_boundary', AC_TABLE.c['gis_boundary'], unique=False, postgresql_using='gist')

CANDIDATES_TABLE = sa.Table('candidates', metadata,
    sa.Column('candidate_id', BIGINT(), sa.Identity(always=True, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('name', TEXT(), nullable=False),
    sa.Column('party_id', BIGINT(), nullable=True),
    sa.PrimaryKeyConstraint('candidate_id', name='candidates_pkey'),
    sa.ForeignKeyConstraint(['party_id'], ['parties.party_id'], name='candidates_party_id_fkey', ),
)

IMPORT_BATCHES_TABLE = sa.Table('import_batches', metadata,
    sa.Column('batch_id', BIGINT(), sa.Identity(always=True, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('election_id', BIGINT(), nullable=True),
    sa.Column('started_at', TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('status', TEXT(), server_default=sa.text("'loading'::text"), nullable=False),
    sa.PrimaryKeyConstraint('batch_id', name='import_batches_pkey'),
    sa.ForeignKeyConstraint(['election_id'], ['elections.election_id'], name='import_batches_election_id_fkey', ),
    sa.CheckConstraint("status = ANY (ARRAY['loading'::text, 'validated'::text, 'completed'::text, 'failed'::text])", name='import_batches_status_check'),
)

ELECTION_CANDIDATES_TABLE = sa.Table('election_candidates', metadata,
    sa.Column('election_id', BIGINT(), nullable=False),
    sa.Column('ac_no', BIGINT(), nullable=False),
    sa.Column('candidate_id', BIGINT(), nullable=False),
    sa.Column('votes_received', BIGINT(), nullable=True),
    sa.PrimaryKeyConstraint('election_id', 'ac_no', 'candidate_id', name='election_candidates_pkey'),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='election_candidates_ac_no_fkey', ),
    sa.ForeignKeyConstraint(['candidate_id'], ['candidates.candidate_id'], name='election_candidates_candidate_id_fkey', ),
    sa.ForeignKeyConstraint(['election_id'], ['elections.election_id'], name='election_candidates_election_id_fkey', ),
    sa.CheckConstraint('votes_received IS NULL OR votes_received >= 0', name='election_candidates_votes_received_check'),
)

POLLING_STATIONS_TABLE = sa.Table('polling_stations', metadata,
    sa.Column('ps_id', BIGINT(), sa.Identity(always=True, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('ac_no', BIGINT(), nullable=False),
    sa.Column('name', TEXT(), nullable=False),
    sa.Column('location', Geometry(geometry_type='POINT', srid=4326, dimension=2, spatial_index=False), nullable=True),
    sa.Column('village_id', BIGINT(), nullable=True),
    sa.PrimaryKeyConstraint('ps_id', name='polling_stations_pkey'),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='polling_stations_ac_no_fkey', ),
    sa.ForeignKeyConstraint(['village_id'], ['villages.village_id'], name='polling_stations_village_id_fkey', ),
)
sa.Index('idx_stations_ac', POLLING_STATIONS_TABLE.c['ac_no'], unique=False)
sa.Index('idx_stations_village', POLLING_STATIONS_TABLE.c['village_id'], unique=False)
sa.Index(
    'idx_polling_stations_ac_village_norm_name',
    POLLING_STATIONS_TABLE.c['ac_no'],
    POLLING_STATIONS_TABLE.c['village_id'],
    sa.func.lower(sa.func.btrim(POLLING_STATIONS_TABLE.c['name'])),
    unique=False,
)

STAGING_ELECTION_CSV_TABLE = sa.Table('staging_election_csv', metadata,
    sa.Column('staging_id', BIGINT(), sa.Identity(always=True, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('batch_id', BIGINT(), nullable=False),
    sa.Column('source_file', TEXT(), nullable=False),
    sa.Column('ac_no', TEXT(), nullable=True),
    sa.Column('ac_name', TEXT(), nullable=True),
    sa.Column('booth_no', TEXT(), nullable=True),
    sa.Column('village', TEXT(), nullable=True),
    sa.Column('station_name_raw', TEXT(), nullable=True),
    sa.Column('station_name_norm', TEXT(), nullable=True),
    sa.Column('village_confidence', TEXT(), nullable=True),
    sa.Column('electors', TEXT(), nullable=True),
    sa.Column('votes_polled', TEXT(), nullable=True),
    sa.Column('valid_votes', TEXT(), nullable=True),
    sa.Column('votes_bjp', TEXT(), nullable=True),
    sa.Column('votes_rld', TEXT(), nullable=True),
    sa.Column('votes_itemised', TEXT(), nullable=True),
    sa.Column('votes_other_nota', TEXT(), nullable=True),
    sa.Column('share_bjp', TEXT(), nullable=True),
    sa.Column('share_rld', TEXT(), nullable=True),
    sa.Column('source_line', INTEGER(), nullable=True),
    sa.PrimaryKeyConstraint('staging_id', name='staging_election_csv_pkey'),
    sa.ForeignKeyConstraint(['batch_id'], ['import_batches.batch_id'], name='staging_election_csv_batch_id_fkey', ),
)

VILLAGES_TABLE = sa.Table('villages', metadata,
    sa.Column('village_id', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('ac_no', BIGINT(), nullable=False),
    sa.Column('name', TEXT(), nullable=False),
    sa.Column('gis_object', Geometry(geometry_type='MULTIPOLYGON', srid=4326, dimension=2, spatial_index=False), nullable=True),
    sa.Column('sentiment', TEXT(), nullable=True),
    sa.Column('village_code', TEXT(), nullable=True),
    sa.Column('location', Geometry(geometry_type='POINT', srid=4326, dimension=2, spatial_index=False), nullable=True),
    sa.Column('locality_type', TEXT(), server_default=sa.text("'unknown'"), nullable=False),
    sa.PrimaryKeyConstraint('village_id', name='villages_pkey'),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='villages_ac_no_fkey', ),
    sa.CheckConstraint(
        "locality_type IN ('village','city_town','ward','area','unknown')",
        name='villages_locality_type_check',
    ),
    sa.UniqueConstraint('ac_no', 'name', name='uq_village_ac_name'),
)
sa.Index('idx_villages_ac', VILLAGES_TABLE.c['ac_no'], unique=False)
sa.Index('idx_villages_geometry', VILLAGES_TABLE.c['gis_object'], unique=False, postgresql_using='gist')
sa.Index('idx_villages_location', VILLAGES_TABLE.c['location'], unique=False, postgresql_using='gist')
sa.Index('uq_villages_village_code', VILLAGES_TABLE.c['village_code'], unique=True, postgresql_where=sa.text('(village_code IS NOT NULL)'))

ELECTION_BOOTHS_TABLE = sa.Table('election_booths', metadata,
    sa.Column('booth_id', BIGINT(), sa.Identity(always=True, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('election_id', BIGINT(), nullable=False),
    sa.Column('ac_no', BIGINT(), nullable=False),
    sa.Column('booth_no', TEXT(), nullable=False),
    sa.Column('booth_name', TEXT(), nullable=True),
    sa.Column('ps_id', BIGINT(), nullable=True),
    sa.Column('village_id', BIGINT(), nullable=True),
    sa.Column('source_file', TEXT(), nullable=True),
    sa.Column('source_line', INTEGER(), nullable=True),
    sa.PrimaryKeyConstraint('booth_id', name='election_booths_pkey'),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='election_booths_ac_no_fkey', ),
    sa.ForeignKeyConstraint(['election_id'], ['elections.election_id'], name='election_booths_election_id_fkey', ),
    sa.ForeignKeyConstraint(['ps_id'], ['polling_stations.ps_id'], name='election_booths_ps_id_fkey', ),
    sa.ForeignKeyConstraint(['village_id'], ['villages.village_id'], name='election_booths_village_id_fkey', ),
)
sa.Index('idx_booths_election_ac', ELECTION_BOOTHS_TABLE.c['election_id'], ELECTION_BOOTHS_TABLE.c['ac_no'], unique=False)
sa.Index('uq_election_booth_source_row', ELECTION_BOOTHS_TABLE.c['election_id'], ELECTION_BOOTHS_TABLE.c['ac_no'], ELECTION_BOOTHS_TABLE.c['source_file'], ELECTION_BOOTHS_TABLE.c['source_line'], unique=True, postgresql_where=sa.text('((source_file IS NOT NULL) AND (source_line IS NOT NULL))'))

SAMPARK_SUTRA_TABLE = sa.Table('sampark_sutra', metadata,
    sa.Column('sid', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('ac_no', BIGINT(), nullable=True),
    sa.Column('phone', TEXT(), nullable=True),
    sa.Column('hashed_password', TEXT(), nullable=True),
    sa.Column('salt', TEXT(), nullable=True),
    sa.Column('name', TEXT(), nullable=True),
    sa.Column('flag', TEXT(), nullable=True),
    sa.Column('village_id', BIGINT(), nullable=True),
    sa.Column('fathers_name', TEXT(), nullable=True),
    sa.Column('age', SMALLINT(), nullable=True),
    sa.Column('EPIC_ID', TEXT(), nullable=True),
    sa.Column('social_media', TEXT(), nullable=True),
    sa.Column('caste', TEXT(), nullable=True),
    sa.PrimaryKeyConstraint('sid', name='sampark_sutra_pkey'),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='sampark_sutra_ac_no_fkey', ),
    sa.ForeignKeyConstraint(['village_id'], ['villages.village_id'], name='village_id', ),
    sa.UniqueConstraint('phone', name='sampark_sutra_phone_key'),
)

VILLAGE_BOUNDARIES_TABLE = sa.Table('village_boundaries', metadata,
    sa.Column('objectid', BIGINT(), nullable=False),
    sa.Column('village_id', BIGINT(), nullable=True),
    sa.Column('ac_no', BIGINT(), nullable=False),
    sa.Column('district_code', INTEGER(), nullable=False),
    sa.Column('vil_lgd', BIGINT(), nullable=True),
    sa.Column('name', TEXT(), nullable=False),
    sa.Column('alternate_name', TEXT(), nullable=True),
    sa.Column('gis_object', Geometry(geometry_type='MULTIPOLYGON', srid=4326, dimension=2, spatial_index=False), nullable=False),
    sa.Column('source_properties', JSONB(astext_type=Text()), nullable=False),
    sa.PrimaryKeyConstraint('objectid', name='village_boundaries_pkey'),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='village_boundaries_ac_no_fkey', ),
    sa.ForeignKeyConstraint(['district_code'], ['districts.district_code'], name='village_boundaries_district_code_fkey', ),
    sa.ForeignKeyConstraint(['village_id'], ['villages.village_id'], name='village_boundaries_village_id_fkey', ),
)
sa.Index('village_boundaries_ac_no_idx', VILLAGE_BOUNDARIES_TABLE.c['ac_no'], unique=False)
sa.Index('village_boundaries_district_code_idx', VILLAGE_BOUNDARIES_TABLE.c['district_code'], unique=False)
sa.Index('village_boundaries_gis_object_gix', VILLAGE_BOUNDARIES_TABLE.c['gis_object'], unique=False, postgresql_using='gist')

BOOTH_RESULTS_TABLE = sa.Table('booth_results', metadata,
    sa.Column('booth_id', BIGINT(), nullable=False),
    sa.Column('electors', BIGINT(), nullable=True),
    sa.Column('votes_polled', BIGINT(), nullable=True),
    sa.Column('valid_votes', BIGINT(), nullable=True),
    sa.Column('votes_bjp', BIGINT(), nullable=True),
    sa.Column('votes_rld', BIGINT(), nullable=True),
    sa.Column('votes_samajwadi', BIGINT(), nullable=True),
    sa.Column('votes_other_nota', BIGINT(), nullable=True),
    sa.Column('share_bjp', NUMERIC(precision=7, scale=4), nullable=True),
    sa.Column('share_rld', NUMERIC(precision=7, scale=4), nullable=True),
    sa.Column('votes_bsp', BIGINT(), server_default=sa.text('0'), nullable=True),
    sa.Column('share_bsp', NUMERIC(), nullable=True),
    sa.Column('votes_inc', BIGINT(), server_default=sa.text('0'), nullable=True),
    sa.Column('share_inc', NUMERIC(), nullable=True),
    sa.Column('votes_aap', BIGINT(), server_default=sa.text('0'), nullable=True),
    sa.Column('share_aap', NUMERIC(), nullable=True),
    sa.Column('votes_aimim', BIGINT(), server_default=sa.text('0'), nullable=True),
    sa.Column('share_aimim', NUMERIC(), nullable=True),
    sa.Column('votes_ind', BIGINT(), server_default=sa.text('0'), nullable=True),
    sa.Column('share_ind', NUMERIC(), nullable=True),
    sa.Column('votes_nota', BIGINT(), server_default=sa.text('0'), nullable=True),
    sa.Column('share_nota', NUMERIC(), nullable=True),
    sa.Column('share_samajwadi', NUMERIC(), nullable=True),
    sa.Column('votes_asp', BIGINT(), server_default=sa.text('0'), nullable=True),
    sa.Column('share_asp', NUMERIC(), nullable=True),
    sa.PrimaryKeyConstraint('booth_id', name='booth_results_pkey'),
    sa.ForeignKeyConstraint(['booth_id'], ['election_booths.booth_id'], name='booth_results_booth_id_fkey', ),
    sa.CheckConstraint('electors IS NULL OR electors >= 0', name='booth_results_electors_check'),
    sa.CheckConstraint('valid_votes IS NULL OR valid_votes >= 0', name='booth_results_valid_votes_check'),
    sa.CheckConstraint('votes_bjp IS NULL OR votes_bjp >= 0', name='booth_results_votes_bjp_check'),
    sa.CheckConstraint('votes_other_nota IS NULL OR votes_other_nota >= 0', name='booth_results_votes_other_nota_check'),
    sa.CheckConstraint('votes_polled IS NULL OR votes_polled >= 0', name='booth_results_votes_polled_check'),
    sa.CheckConstraint('votes_rld IS NULL OR votes_rld >= 0', name='booth_results_votes_rld_check'),
    sa.CheckConstraint('votes_samajwadi IS NULL OR votes_samajwadi >= 0', name='booth_results_votes_samajwadi_check'),
)

CALL_TABLE = sa.Table('call', metadata,
    sa.Column('cid', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('sid', BIGINT(), nullable=True),
    sa.Column('ac_no', BIGINT(), nullable=False),
    sa.Column('summary', TEXT(), nullable=True),
    sa.Column('category', TEXT(), server_default=sa.text("''::text"), nullable=False),
    sa.Column('location', Geometry(geometry_type='POINT', srid=4326, dimension=2, spatial_index=False), nullable=True),
    sa.Column('flag', TEXT(), nullable=True),
    sa.Column('created_at', TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('feedback', TEXT(), nullable=False),
    sa.Column('provider', TEXT(), nullable=True),
    sa.Column('provider_call_id', TEXT(), nullable=True),
    sa.Column('village_id', BIGINT(), nullable=True),
    sa.Column('caller_pid', BIGINT(), nullable=True),
    sa.Column('response_status', TEXT(), nullable=True),
    sa.PrimaryKeyConstraint('cid', name='call_pkey'),
    sa.ForeignKeyConstraint(['caller_pid'], ['call_centre_user.pid'], name='call_caller_pid_fkey', ),
    sa.ForeignKeyConstraint(['village_id'], ['villages.village_id'], name='call_village_id_fkey', ),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='problems_ac_no_fkey', ),
    sa.ForeignKeyConstraint(['sid'], ['sampark_sutra.sid'], name='problems_sid_fkey', ondelete='SET NULL'),
    sa.CheckConstraint("response_status IS NULL OR (response_status = ANY (ARRAY['NOT RECEIVE'::text, 'CALL BACK'::text, 'DETAIL NOT SHARE'::text, 'EPIC ID NEEDED'::text, 'INVALID NUMBER'::text, 'WRONG NUMBER'::text, 'VERIFIED'::text, 'NOT INTERESTED'::text]))", name='call_response_status_check'),
)
sa.Index('call_area_date_idx', CALL_TABLE.c['ac_no'], CALL_TABLE.c['created_at'].desc(), unique=False)
sa.Index('call_provider_call_id_key', CALL_TABLE.c['provider'], CALL_TABLE.c['provider_call_id'], unique=True, postgresql_where=sa.text('(provider_call_id IS NOT NULL)'))
sa.Index('call_village_date_idx', CALL_TABLE.c['village_id'], CALL_TABLE.c['created_at'].desc(), unique=False, postgresql_where=sa.text('(village_id IS NOT NULL)'))
sa.Index('idx_call_caller_created_at', CALL_TABLE.c['caller_pid'], CALL_TABLE.c['created_at'].desc(), unique=False, postgresql_where=sa.text('(caller_pid IS NOT NULL)'))
sa.Index('idx_call_response_status', CALL_TABLE.c['response_status'], unique=False, postgresql_where=sa.text('(response_status IS NOT NULL)'))
sa.Index('idx_call_sid_created_at', CALL_TABLE.c['sid'], CALL_TABLE.c['created_at'].desc(), CALL_TABLE.c['cid'].desc(), unique=False)
sa.Index('idx_problems_ac', CALL_TABLE.c['ac_no'], unique=False)
sa.Index('idx_problems_location', CALL_TABLE.c['location'], unique=False, postgresql_using='gist')

VILLAGE_BOUNDARY_CSV_MATCH_REVIEW_TABLE = sa.Table('village_boundary_csv_match_review', metadata,
    sa.Column('boundary_objectid', BIGINT(), nullable=False),
    sa.Column('village_id', BIGINT(), nullable=False),
    sa.Column('ac_no', BIGINT(), nullable=False),
    sa.Column('boundary_name', TEXT(), nullable=False),
    sa.Column('alternate_name', TEXT(), nullable=True),
    sa.Column('vil_lgd', BIGINT(), nullable=True),
    sa.Column('source_csv_labels', ARRAY(TEXT()), server_default=sa.text("'{}'::text[]"), nullable=False),
    sa.Column('source_election_years', ARRAY(INTEGER()), server_default=sa.text("'{}'::integer[]"), nullable=False),
    sa.Column('booth_count', BIGINT(), server_default=sa.text('0'), nullable=False),
    sa.Column('result_booth_count', BIGINT(), server_default=sa.text('0'), nullable=False),
    sa.Column('candidate_score', REAL(), nullable=False),
    sa.Column('candidate_margin', REAL(), nullable=False),
    sa.Column('review_status', TEXT(), server_default=sa.text("'pending'::text"), nullable=False),
    sa.Column('updated_at', TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('boundary_objectid', 'village_id', name='village_boundary_csv_match_review_pkey'),
    sa.ForeignKeyConstraint(['boundary_objectid'], ['village_boundaries.objectid'], name='village_boundary_csv_match_review_boundary_objectid_fkey', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['village_id'], ['villages.village_id'], name='village_boundary_csv_match_review_village_id_fkey', ondelete='CASCADE'),
)

VILLAGE_BOUNDARY_VILLAGE_LINKS_TABLE = sa.Table('village_boundary_village_links', metadata,
    sa.Column('boundary_objectid', BIGINT(), nullable=False),
    sa.Column('village_id', BIGINT(), nullable=False),
    sa.Column('source_csv_labels', ARRAY(TEXT()), server_default=sa.text("'{}'::text[]"), nullable=False),
    sa.Column('source_election_years', ARRAY(INTEGER()), server_default=sa.text("'{}'::integer[]"), nullable=False),
    sa.Column('match_method', TEXT(), nullable=False),
    sa.Column('created_at', TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('boundary_objectid', 'village_id', name='village_boundary_village_links_pkey'),
    sa.ForeignKeyConstraint(['boundary_objectid'], ['village_boundaries.objectid'], name='village_boundary_village_links_boundary_objectid_fkey', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['village_id'], ['villages.village_id'], name='village_boundary_village_links_village_id_fkey', ondelete='CASCADE'),
)
sa.Index('idx_village_boundary_village_links_village', VILLAGE_BOUNDARY_VILLAGE_LINKS_TABLE.c['village_id'], unique=False)
