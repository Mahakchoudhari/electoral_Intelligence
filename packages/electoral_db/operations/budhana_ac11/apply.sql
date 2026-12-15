-- psql -X -v ON_ERROR_STOP=1 -f this-file; run from repository root, umask 077.
-- Exact 91-row cleanup only. Snapshot backup path is local and ignored by git.
\set ON_ERROR_STOP on
BEGIN;
\ir guards.sql
DO $$ DECLARE fk record; matched boolean; conditions text; BEGIN
 IF (SELECT count(*) FROM budhana_manifest)<>91 OR
    (SELECT count(*) FROM public.village_boundaries WHERE ac_no=11 AND name ~ '^Locality [0-9]+$')<>91 THEN
  RAISE EXCEPTION 'Expected exactly the reviewed 91 placeholders'; END IF;
 IF EXISTS (SELECT 1 FROM budhana_manifest m LEFT JOIN public.village_boundaries b USING(objectid)
  LEFT JOIN public.village_boundaries canonical ON canonical.objectid=m.canonical_objectid
  WHERE b.objectid IS NULL OR b.ac_no<>11 OR b.name<>('Locality '||b.objectid)
    OR b.village_id IS NOT NULL OR b.vil_lgd IS NOT NULL OR b.alternate_name IS NOT NULL
    OR b.source_properties->>'polygon_object_id' IS DISTINCT FROM m.canonical_objectid::text
    OR encode(sha256(convert_to(row_to_json(b)::text,'UTF8')),'hex') IS DISTINCT FROM m.row_sha256
    OR encode(sha256(convert_to(row_to_json(canonical)::text,'UTF8')),'hex') IS DISTINCT FROM m.canonical_sha256
    OR NOT ST_Equals(b.gis_object,canonical.gis_object)) THEN
  RAISE EXCEPTION 'Record, source polygon, or identity drifted from reviewed manifest'; END IF;
 IF (SELECT count(*) FROM budhana_manifest m JOIN public.village_boundaries b
     ON b.objectid=m.canonical_objectid WHERE b.ac_no<>11)<>74 THEN
  RAISE EXCEPTION 'Expected 74 cross-AC and 17 same-AC copies'; END IF;
 -- Inspect ALL incoming FKs (including new/composite ones), not only known CASCADE FKs.
 FOR fk IN SELECT c.oid,c.conrelid,c.conname,c.conkey,c.confkey FROM pg_constraint c
    WHERE c.contype='f' AND c.confrelid='public.village_boundaries'::regclass LOOP
  SELECT string_agg(format('child.%I = parent.%I',ca.attname,pa.attname),' AND ' ORDER BY keys.ord)
   INTO conditions FROM unnest(fk.conkey,fk.confkey) WITH ORDINALITY keys(child_att,parent_att,ord)
   JOIN pg_attribute ca ON ca.attrelid=fk.conrelid AND ca.attnum=keys.child_att
   JOIN pg_attribute pa ON pa.attrelid='public.village_boundaries'::regclass AND pa.attnum=keys.parent_att;
  EXECUTE format('SELECT EXISTS(SELECT 1 FROM %s child JOIN public.village_boundaries parent ON %s
    JOIN budhana_manifest m ON m.objectid=parent.objectid)',fk.conrelid::regclass,conditions) INTO matched;
  IF matched THEN RAISE EXCEPTION 'Dependent rows exist through %',fk.conname; END IF;
 END LOOP;
 IF EXISTS(SELECT 1 FROM public.root_admin_audit_logs a JOIN budhana_manifest m ON a.entity_id=m.objectid::text) THEN
  RAISE EXCEPTION 'Audit references appeared'; END IF;
END $$;
\copy (SELECT b.* FROM public.village_boundaries b JOIN budhana_manifest m USING(objectid) ORDER BY b.objectid) TO 'audits/budhana-ac11-20261214/placeholder-backup.csv' WITH (FORMAT csv, HEADER true)
DELETE FROM public.village_boundaries b USING budhana_manifest m WHERE b.objectid=m.objectid AND b.ac_no=11;
DO $$ BEGIN
 IF EXISTS(SELECT 1 FROM public.village_boundaries b JOIN budhana_manifest m USING(objectid)) THEN
  RAISE EXCEPTION 'Cleanup incomplete'; END IF;
END $$;
\ir postconditions.sql
COMMIT;
