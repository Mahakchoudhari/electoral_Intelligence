"""Legacy models use frozen metadata and FK-derived SQLAlchemy relationships.
No live reflection or connection occurs during import.
"""
from sqlalchemy.ext.automap import automap_base, generate_relationship
from sqlalchemy.orm import interfaces
from .legacy_catalog import metadata

NAMES = {'ac': 'Ac', 'districts': 'Districts', 'villages': 'Villages', 'polling_stations': 'PollingStations', 'elections': 'Elections', 'election_booths': 'ElectionBooths', 'booth_results': 'BoothResults', 'call': 'Call', 'sampark_sutra': 'SamparkSutra', 'sampark_sutra_audit_log': 'SamparkSutraAuditLog', 'call_centre_user': 'CallCentreUser', 'parties': 'Parties', 'candidates': 'Candidates', 'election_candidates': 'ElectionCandidates', 'import_batches': 'ImportBatches', 'staging_election_csv': 'StagingElectionCsv', 'village_boundaries': 'VillageBoundaries', 'village_boundary_village_links': 'VillageBoundaryVillageLinks', 'village_boundary_csv_match_review': 'VillageBoundaryCsvMatchReview'}
Base = automap_base(metadata=metadata)
def _relationships(base, direction, return_fn, attrname, local_cls, referred_cls, **kw):
    # Let the actual FK decide RESTRICT/CASCADE/SET NULL; never infer orphan deletes.
    if direction is interfaces.ONETOMANY:
        kw['cascade'] = 'save-update, merge'
        kw['passive_deletes'] = 'all'
    return generate_relationship(base, direction, return_fn, attrname, local_cls, referred_cls, **kw)

Base.prepare(classname_for_table=lambda base, name, table: NAMES[name], generate_relationship=_relationships)
for _name, _class in NAMES.items():
    globals()[_class] = Base.classes[_class]
    globals()[_name.upper() + '_TABLE'] = metadata.tables[_name]
APP_PUBLIC_TABLE_NAMES = MANAGED_TABLE_NAMES = frozenset(NAMES)
EXCLUDED_PUBLIC_TABLE_NAMES = frozenset({'spatial_ref_sys', 'alembic_version'})
# Compatibility alias; the physical table retains its original review name.
VillageBoundaryCsvMatches = VillageBoundaryCsvMatchReview
VILLAGE_BOUNDARY_CSV_MATCHES_TABLE = VILLAGE_BOUNDARY_CSV_MATCH_REVIEW_TABLE
