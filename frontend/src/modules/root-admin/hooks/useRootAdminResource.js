import { useCallback, useEffect, useEffectEvent, useState } from "react";
import { subscribeMockRepository } from "../mocks/mockRepository.js";

/**
 * Loads Root Admin page data.
 * Mock modules refresh when the shared repository mutates.
 * Live modules (User Management) skip mock subscription — call reload() after mutations.
 */
export function useRootAdminResource(fetcher, resourceKey, { subscribeMock = true } = {}) {
  const [result, setResult] = useState(null);
  const [revision, setRevision] = useState(0);
  const fetchResource = useEffectEvent(fetcher);

  const reload = useCallback(() => {
    setRevision((current) => current + 1);
  }, []);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const data = await fetchResource();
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
    return () => { active = false; };
  }, [resourceKey, revision]);

  useEffect(() => {
    if (!subscribeMock) return undefined;
    return subscribeMockRepository(reload);
  }, [reload, subscribeMock]);

  const current = result?.resourceKey === resourceKey ? result : null;
  const loading = !current || current.revision !== revision;
  return { data: current?.data ?? null, loading, error: loading ? "" : current.error, reload };
}
