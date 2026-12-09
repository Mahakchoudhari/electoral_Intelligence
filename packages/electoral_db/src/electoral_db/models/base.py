"""One authoritative metadata registry for the frozen Better NF application schema."""
from sqlalchemy.orm import DeclarativeBase

class Base(DeclarativeBase):
    pass

APP_PUBLIC_TABLE_NAMES = frozenset(['ac', 'booth_history', 'booth_results', 'booth_votes', 'call', 'call_centre_user', 'candidates', 'districts', 'election_booths', 'election_candidates', 'elections', 'import_batches', 'parties', 'polling_stations', 'sampark_sutra', 'staging_election_csv', 'states', 'urban_wards', 'village_boundaries', 'village_boundary_csv_matches', 'village_boundary_village_links', 'villages'])
MANAGED_TABLE_NAMES = APP_PUBLIC_TABLE_NAMES
EXCLUDED_PUBLIC_TABLE_NAMES = frozenset({"spatial_ref_sys", "locality_schema_migrations"})
