-- All election results, links, original polygons, and other-AC rows must match.
DO $$ DECLARE t record; actual text; BEGIN
 FOR t IN SELECT * FROM protected_baseline LOOP
  EXECUTE format('SELECT md5(coalesce(string_agg(h,'''' ORDER BY h),'''')) FROM
   (SELECT md5(row_to_json(r)::text) h FROM public.%I r) hashes',t.table_name) INTO actual;
  IF actual IS DISTINCT FROM t.digest THEN RAISE EXCEPTION 'Protected table changed: %',t.table_name; END IF;
 END LOOP;
 IF EXISTS (SELECT 1 FROM retained_boundary_baseline x FULL JOIN
  (SELECT b.objectid,encode(sha256(convert_to(row_to_json(b)::text,'UTF8')),'hex') AS digest
   FROM public.village_boundaries b WHERE NOT EXISTS(SELECT 1 FROM budhana_manifest m WHERE m.objectid=b.objectid)) y
  USING(objectid) WHERE x.digest IS DISTINCT FROM y.digest) THEN
  RAISE EXCEPTION 'Canonical, retained, or other-AC boundary changed';
 END IF;
 IF EXISTS (
  SELECT 1 FROM (VALUES (2017,350::bigint,350::bigint,240598::numeric),
                           (2022,404::bigint,404::bigint,253080::numeric)) expected(year,booths,results,polled)
  LEFT JOIN (SELECT e.election_year,count(*) booths,count(br.booth_id) results,sum(br.votes_polled) polled
    FROM public.election_booths eb JOIN public.elections e USING(election_id)
    LEFT JOIN public.booth_results br USING(booth_id) WHERE eb.ac_no=11 GROUP BY e.election_year) actual
  ON actual.election_year=expected.year
  WHERE actual.booths IS DISTINCT FROM expected.booths OR actual.results IS DISTINCT FROM expected.results
    OR actual.polled IS DISTINCT FROM expected.polled
 ) THEN RAISE EXCEPTION 'Mandatory AC11 election totals changed'; END IF;
END $$;
