"""Elections models aligned to the frozen Better NF structural reference."""

import sqlalchemy as sa
from sqlalchemy import BIGINT, INTEGER, NUMERIC, TEXT
from geoalchemy2 import Geometry
from .base import Base


ELECTIONS_TABLE = sa.Table(
    'elections', Base.metadata,
    sa.Column('election_id', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('election_year', INTEGER(), nullable=False),
    sa.Column('election_type', TEXT(), nullable=False),
    sa.Column('election_name', TEXT(), nullable=False),
    sa.PrimaryKeyConstraint('election_id', name='elections_pkey'),
    sa.UniqueConstraint('election_year', 'election_type', 'election_name', name='elections_election_year_election_type_election_name_key'),
)

class Elections(Base):
    __table__ = ELECTIONS_TABLE


PARTIES_TABLE = sa.Table(
    'parties', Base.metadata,
    sa.Column('party_id', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('name', TEXT(), nullable=False),
    sa.Column('abbreviation', TEXT(), nullable=False),
    sa.PrimaryKeyConstraint('party_id', name='parties_pkey'),
    sa.UniqueConstraint('abbreviation', name='parties_abbreviation_key'),
)

class Parties(Base):
    __table__ = PARTIES_TABLE


CANDIDATES_TABLE = sa.Table(
    'candidates', Base.metadata,
    sa.Column('candidate_id', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('name', TEXT(), nullable=False),
    sa.PrimaryKeyConstraint('candidate_id', name='candidates_pkey'),
)

class Candidates(Base):
    __table__ = CANDIDATES_TABLE


ELECTION_CANDIDATES_TABLE = sa.Table(
    'election_candidates', Base.metadata,
    sa.Column('election_candidate_id', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('election_id', BIGINT(), nullable=False),
    sa.Column('ac_no', BIGINT(), nullable=False),
    sa.Column('candidate_id', BIGINT(), nullable=False),
    sa.Column('party_id', BIGINT(), nullable=True),
    sa.Column('source_candidate_label', TEXT(), nullable=False),
    sa.Column('votes_received', BIGINT(), nullable=True, comment='Reported/source candidate total (may include postal votes); booth sum is exposed separately.'),
    sa.PrimaryKeyConstraint('election_candidate_id', name='election_candidates_pkey'),
    sa.ForeignKeyConstraint(['ac_no'], ['ac.ac_no'], name='election_candidates_ac_no_fkey'),
    sa.ForeignKeyConstraint(['candidate_id'], ['candidates.candidate_id'], name='election_candidates_candidate_id_fkey'),
    sa.ForeignKeyConstraint(['election_id'], ['elections.election_id'], name='election_candidates_election_id_fkey'),
    sa.ForeignKeyConstraint(['party_id'], ['parties.party_id'], name='election_candidates_party_id_fkey'),
    sa.UniqueConstraint('election_candidate_id', 'election_id', 'ac_no', name='election_candidates_election_candidate_id_election_id_ac_no_key'),
    sa.UniqueConstraint('election_id', 'ac_no', 'candidate_id', name='election_candidates_election_id_ac_no_candidate_id_key'),
    sa.UniqueConstraint('election_id', 'ac_no', 'source_candidate_label', name='election_candidates_election_id_ac_no_source_candidate_labe_key'),
    sa.CheckConstraint('votes_received >= 0', name='election_candidates_votes_received_check'),
)

class ElectionCandidates(Base):
    __table__ = ELECTION_CANDIDATES_TABLE


BOOTH_RESULTS_TABLE = sa.Table(
    'booth_results', Base.metadata,
    sa.Column('booth_id', BIGINT(), nullable=False),
    sa.Column('electors', BIGINT(), nullable=True),
    sa.Column('votes_polled', BIGINT(), nullable=True),
    sa.Column('valid_votes', BIGINT(), nullable=True),
    sa.Column('votes_itemised', BIGINT(), nullable=True),
    sa.Column('votes_other_nota', BIGINT(), nullable=True),
    sa.Column('votes_nota', BIGINT(), nullable=True),
    sa.Column('share_nota', NUMERIC(), nullable=True, comment='Imported source NOTA share; calculated_share_nota in the view uses votes polled.'),
    sa.PrimaryKeyConstraint('booth_id', name='booth_results_pkey'),
    sa.ForeignKeyConstraint(['booth_id'], ['election_booths.booth_id'], name='booth_results_booth_id_fkey'),
    sa.CheckConstraint('votes_polled <= electors', name='booth_results_check'),
    sa.CheckConstraint('valid_votes <= votes_polled', name='booth_results_check1'),
    sa.CheckConstraint('electors >= 0', name='booth_results_electors_check'),
    sa.CheckConstraint('share_nota >= 0::numeric AND share_nota <= 1::numeric', name='booth_results_share_nota_check'),
    sa.CheckConstraint('valid_votes >= 0', name='booth_results_valid_votes_check'),
    sa.CheckConstraint('votes_itemised >= 0', name='booth_results_votes_itemised_check'),
    sa.CheckConstraint('votes_nota >= 0', name='booth_results_votes_nota_check'),
    sa.CheckConstraint('votes_other_nota >= 0', name='booth_results_votes_other_nota_check'),
    sa.CheckConstraint('votes_polled >= 0', name='booth_results_votes_polled_check'),
)

class BoothResults(Base):
    __table__ = BOOTH_RESULTS_TABLE


BOOTH_VOTES_TABLE = sa.Table(
    'booth_votes', Base.metadata,
    sa.Column('booth_id', BIGINT(), nullable=False),
    sa.Column('election_candidate_id', BIGINT(), nullable=False),
    sa.Column('election_id', BIGINT(), nullable=False),
    sa.Column('ac_no', BIGINT(), nullable=False),
    sa.Column('votes', BIGINT(), nullable=False),
    sa.Column('vote_share', NUMERIC(), nullable=True, comment='Imported source vote share; calculated_vote_share in the view uses valid votes.'),
    sa.PrimaryKeyConstraint('booth_id', 'election_candidate_id', name='booth_votes_pkey'),
    sa.ForeignKeyConstraint(['booth_id', 'election_id', 'ac_no'], ['election_booths.booth_id', 'election_booths.election_id', 'election_booths.ac_no'], name='booth_votes_booth_id_election_id_ac_no_fkey'),
    sa.ForeignKeyConstraint(['election_candidate_id', 'election_id', 'ac_no'], ['election_candidates.election_candidate_id', 'election_candidates.election_id', 'election_candidates.ac_no'], name='booth_votes_election_candidate_id_election_id_ac_no_fkey'),
    sa.CheckConstraint('vote_share >= 0::numeric AND vote_share <= 1::numeric', name='booth_votes_vote_share_check'),
    sa.CheckConstraint('votes >= 0', name='booth_votes_votes_check'),
)
BOOTH_VOTES_TABLE.append_constraint(sa.Index('idx_votes_candidate', BOOTH_VOTES_TABLE.c['election_candidate_id'], BOOTH_VOTES_TABLE.c['election_id'], BOOTH_VOTES_TABLE.c['ac_no'], unique=False))

class BoothVotes(Base):
    __table__ = BOOTH_VOTES_TABLE

__all__ = ['ELECTIONS_TABLE', 'Elections', 'PARTIES_TABLE', 'Parties', 'CANDIDATES_TABLE', 'Candidates', 'ELECTION_CANDIDATES_TABLE', 'ElectionCandidates', 'BOOTH_RESULTS_TABLE', 'BoothResults', 'BOOTH_VOTES_TABLE', 'BoothVotes']
