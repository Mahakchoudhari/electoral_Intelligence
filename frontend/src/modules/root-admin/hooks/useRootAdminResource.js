import { useCallback, useEffect, useEffectEvent, useState } from "react";

/**
 * Loads Root Admin page data from live API fetchers.
 * Call reload() after mutations; there is no mock-repository subscription.
 */
export function useRootAdminResource(fetcher, resourceKey) {
  const [result, setResult] = useState(null);
  const [revision, setRevision] = useState(0);
  const fetchResource = useEffectEvent(fetcher);

  const reload = useCallback(() => {
    setRevision((current) => current + 1);
  }, []);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    async function load() {
      try {
        const data = await fetchResource({ signal: controller.signal });
        if (active) setResult({ resourceKey, revision, data, error: "" });
      } catch (err) {
        if (active) {
          setResult({
            resourceKey,
            revision,
            data: null,
            error: err?.message || "Failed to load Root Admin data.",
          });
        }
      }
    }
    load();
    return () => {
      active = false;
      controller.abort();
    };
  }, [resourceKey, revision]);

  const current = result?.resourceKey === resourceKey ? result : null;
  const loading = !current || current.revision !== revision;
  return { data: current?.data ?? null, loading, error: loading ? "" : current.error, reload };
}
