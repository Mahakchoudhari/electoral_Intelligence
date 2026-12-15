"""Polling station, election booth, and Polling Identity domain mappings."""
from ..application_models import (
    Base,
    POLLING_STATIONS_TABLE,
    PollingStations,
    ELECTION_BOOTHS_TABLE,
    ElectionBooths,
    POLLING_IDENTITY_JOBS_TABLE,
    PollingIdentityJobs,
    POLLING_IDENTITY_PROPOSALS_TABLE,
    PollingIdentityProposals,
)

__all__ = [
    'POLLING_STATIONS_TABLE',
    'PollingStations',
    'ELECTION_BOOTHS_TABLE',
    'ElectionBooths',
    'POLLING_IDENTITY_JOBS_TABLE',
    'PollingIdentityJobs',
    'POLLING_IDENTITY_PROPOSALS_TABLE',
    'PollingIdentityProposals',
]
