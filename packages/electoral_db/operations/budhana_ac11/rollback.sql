-- Restore exact original rows; never overwrite a reused ID or discard dependencies.
\set ON_ERROR_STOP on
BEGIN;
\ir guards.sql
CREATE TEMP TABLE budhana_restore (LIKE public.village_boundaries) ON COMMIT DROP;
\copy budhana_restore FROM 'audits/budhana-ac11-20261214/placeholder-backup.csv' WITH (FORMAT csv, HEADER true)
DO $$ BEGIN
 IF (SELECT count(*) FROM budhana_restore)<>91 OR EXISTS(
   SELECT 1 FROM budhana_restore b FULL JOIN budhana_manifest m USING(objectid)
   WHERE b.objectid IS NULL OR m.objectid IS NULL OR b.ac_no<>11
    OR encode(sha256(convert_to(row_to_json(b)::text,'UTF8')),'hex') IS DISTINCT FROM m.row_sha256) THEN
  RAISE EXCEPTION 'Rollback backup differs from reviewed original records'; END IF;
 IF EXISTS(SELECT 1 FROM public.village_boundaries b JOIN budhana_manifest m USING(objectid)) THEN
  RAISE EXCEPTION 'Rollback ID collision; investigate instead of overwriting'; END IF;
END $$;
INSERT INTO public.village_boundaries SELECT * FROM budhana_restore ORDER BY objectid;
\ir postconditions.sql
COMMIT;
