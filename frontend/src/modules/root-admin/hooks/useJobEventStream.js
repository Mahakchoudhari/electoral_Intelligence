import { useEffect, useState } from "react";
import { JOB_SSE_ENABLED, subscribeJobEventStream } from "./jobEventStreamManager.js";

/**
 * Shared SSE subscription (one connection per AC + domain set per session).
 */
export function useJobEventStream({ acNo, domains = "gis,polling_identity", onEvent, enabled = true }) {
  const [streamHealthy, setStreamHealthy] = useState(false);

  useEffect(() => {
    if (!enabled || !acNo) {
      setStreamHealthy(false);
      return undefined;
    }
    const sub = subscribeJobEventStream({
      acNo,
      domains,
      enabled,
      listener: (envelope) => {
        if (onEvent) onEvent(envelope);
      },
    });
    const timer = setInterval(() => setStreamHealthy(sub.healthy()), 1000);
    return () => {
      clearInterval(timer);
      sub.unsubscribe();
      setStreamHealthy(false);
    };
  }, [acNo, domains, enabled, onEvent]);

  return { streamHealthy, sseEnabled: JOB_SSE_ENABLED };
}