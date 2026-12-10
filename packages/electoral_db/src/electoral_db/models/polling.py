"""Polling station and election booth domain mappings."""
from ..application_models import (
    Base,
    POLLING_STATIONS_TABLE,
    PollingStations,
    ELECTION_BOOTHS_TABLE,
    ElectionBooths,
)

__all__ = [
    'POLLING_STATIONS_TABLE',
    'PollingStations',
    'ELECTION_BOOTHS_TABLE',
    'ElectionBooths',
]
