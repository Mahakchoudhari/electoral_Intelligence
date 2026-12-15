-- Backfill polling_stations.village_id from unambiguous election_booths links.
-- Rule: exactly one distinct non-null booth village_id for the station, same AC.
-- Leaves ambiguous / unlinked stations NULL. Does not invent localities.

WITH station_links AS (
  SELECT
    eb.ps_id,
    array_agg(DISTINCT eb.village_id) FILTER (WHERE eb.village_id IS NOT NULL) AS village_ids
  FROM public.election_booths eb
  WHERE eb.ps_id IS NOT NULL
  GROUP BY eb.ps_id
),
candidates AS (
  SELECT
    sl.ps_id,
    (sl.village_ids)[1] AS village_id
  FROM station_links sl
  JOIN public.polling_stations ps ON ps.ps_id = sl.ps_id
  JOIN public.villages v ON v.village_id = (sl.village_ids)[1]
  WHERE cardinality(sl.village_ids) = 1
    AND v.ac_no = ps.ac_no
    AND ps.village_id IS NULL
)
UPDATE public.polling_stations ps
SET village_id = c.village_id
FROM candidates c
WHERE ps.ps_id = c.ps_id;

-- Summary (run after):
-- SELECT
--   (SELECT COUNT(*) FROM polling_stations) AS stations_total,
--   (SELECT COUNT(*) FROM polling_stations WHERE village_id IS NOT NULL) AS stations_linked,
--   (SELECT COUNT(*) FROM (
--      SELECT eb.ps_id
--      FROM election_booths eb
--      WHERE eb.ps_id IS NOT NULL AND eb.village_id IS NOT NULL
--      GROUP BY eb.ps_id
--      HAVING COUNT(DISTINCT eb.village_id) > 1
--   ) a) AS stations_ambiguous;
