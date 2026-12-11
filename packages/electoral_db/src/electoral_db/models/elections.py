"""Election, party, candidate, and booth-result domain mappings."""
from ..application_models import (
    Base,
    ELECTIONS_TABLE,
    Elections,
    PARTIES_TABLE,
    Parties,
    CANDIDATES_TABLE,
    Candidates,
    ELECTION_CANDIDATES_TABLE,
    ElectionCandidates,
    BOOTH_RESULTS_TABLE,
    BoothResults,
    BOOTH_RESULT_CORRECTIONS_TABLE,
    BoothResultCorrections,
)

__all__ = [
    'ELECTIONS_TABLE',
    'Elections',
    'PARTIES_TABLE',
    'Parties',
    'CANDIDATES_TABLE',
    'Candidates',
    'ELECTION_CANDIDATES_TABLE',
    'ElectionCandidates',
    'BOOTH_RESULTS_TABLE',
    'BoothResults',
    'BOOTH_RESULT_CORRECTIONS_TABLE',
    'BoothResultCorrections',
]
