-- Shared preconditions. Reviewed manifest is data-only: no schema/Alembic change.
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
SET LOCAL row_security=off;
DO $$ BEGIN
 IF NOT (current_database()='budhana_ac11_20261214' OR COALESCE((
    current_database()='neondb'
    AND current_setting('gis.budhana_ac11_live_approval',true)='2026-12-14-user-approved-ac11-only'
    AND current_setting('gis.verified_host',true)='ep-dry-hill-bixv1rls.c-5.ap-southeast-1.aws.neon.tech'
 ),false)) THEN
  RAISE EXCEPTION 'Target not authorized for the reviewed Budhana-only correction';
 END IF;
 IF (SELECT array_agg(version_num::text ORDER BY version_num) FROM public.alembic_version)
    IS DISTINCT FROM ARRAY['legacy_20261211_06'] THEN
  RAISE EXCEPTION 'Unexpected Alembic revision';
 END IF;
END $$;
LOCK TABLE public.village_boundaries IN ACCESS EXCLUSIVE MODE;
LOCK TABLE public.root_admin_audit_logs IN SHARE ROW EXCLUSIVE MODE;
DO $$ BEGIN
 IF EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid='public.village_boundaries'::regclass AND NOT tgisinternal) THEN
  RAISE EXCEPTION 'Unreviewed boundary trigger';
 END IF;
END $$;
\ir manifest.sql
CREATE TEMP TABLE protected_baseline(table_name text PRIMARY KEY, digest text) ON COMMIT DROP;
DO $$ DECLARE t record; digest text; BEGIN
 FOR t IN SELECT tablename FROM pg_tables WHERE schemaname='public'
   AND tablename NOT IN ('village_boundaries','spatial_ref_sys') ORDER BY tablename LOOP
  EXECUTE format('SELECT md5(coalesce(string_agg(h,'''' ORDER BY h),'''')) FROM
   (SELECT md5(row_to_json(r)::text) h FROM public.%I r) hashes',t.tablename) INTO digest;
  INSERT INTO protected_baseline VALUES(t.tablename,digest);
 END LOOP;
END $$;
CREATE TEMP TABLE retained_boundary_baseline ON COMMIT DROP AS
 SELECT b.objectid,encode(sha256(convert_to(row_to_json(b)::text,'UTF8')),'hex') AS digest
 FROM public.village_boundaries b WHERE NOT EXISTS (SELECT 1 FROM budhana_manifest m WHERE m.objectid=b.objectid);
\copy protected_baseline TO 'audits/budhana-ac11-20261214/protected-table-baseline.csv' WITH (FORMAT csv, HEADER true)
\copy retained_boundary_baseline TO 'audits/budhana-ac11-20261214/retained-boundary-baseline.csv' WITH (FORMAT csv, HEADER true)
