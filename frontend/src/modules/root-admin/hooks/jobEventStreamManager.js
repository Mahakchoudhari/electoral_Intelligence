/**
 * Single shared SSE connection per (acNo, domains) — ref-counted subscribers.
 */
import { buildAnalyticsApiUrl } from "../../../app/config/env.js";
import { readRootAdminToken } from "../../../shared/auth/sessionKeys.js";

export const JOB_SSE_ENABLED =
  import.meta.env.VITE_JOB_SSE === "1" || import.meta.env.VITE_JOB_SSE === "true";

const connections = new Map();

function streamKey(acNo, domains) {
  return `${acNo}:${domains}`;
}

function flushCoalesced(entry) {
  if (!entry.coalesceTimer) return;
  clearTimeout(entry.coalesceTimer);
  entry.coalesceTimer = null;
  const pending = entry.coalescePending;
  entry.coalescePending = null;
  if (!pending) return;
  for (const listener of entry.listeners) {
    try {
      listener(pending);
    } catch {
      /* subscriber */
    }
  }
}

function deliver(entry, envelope) {
  const type = envelope?.type;
  if (type === "job.completed" || type === "job.failed" || type === "job.cancelled") {
    flushCoalesced(entry);
    for (const listener of entry.listeners) {
      try {
        listener(envelope);
      } catch {
        /* subscriber */
      }
    }
    return;
  }
  if (envelope?.type === "job.progress" || envelope?.type === "job.phase") {
    entry.coalescePending = envelope;
    if (!entry.coalesceTimer) {
      entry.coalesceTimer = setTimeout(() => flushCoalesced(entry), 300);
    }
    return;
  }
  flushCoalesced(entry);
  for (const listener of entry.listeners) {
    try {
      listener(envelope);
    } catch {
      /* subscriber */
    }
  }
}

async function runConnection(entry) {
  const token = readRootAdminToken();
  if (!token) return;
  const params = new URLSearchParams({
    ac_no: String(entry.acNo),
    domains: entry.domains,
  });
  const url = buildAnalyticsApiUrl(`/api/root-admin/job-stream?${params.toString()}`);
  let backoff = 5000;
  while (!entry.stopped && entry.refCount > 0) {
    entry.controller = new AbortController();
    try {
      const res = await fetch(url, {
        headers: { Authorization: `Bearer ${token}`, Accept: "text/event-stream" },
        signal: entry.controller.signal,
      });
      if (!res.ok || !res.body) throw new Error(`SSE ${res.status}`);
      entry.healthy = true;
      backoff = 5000;
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      while (!entry.stopped && entry.refCount > 0) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split("\n\n");
        buffer = parts.pop() || "";
        for (const block of parts) {
          const dataLine = block.split("\n").find((l) => l.startsWith("data:"));
          if (!dataLine) continue;
          try {
            deliver(entry, JSON.parse(dataLine.slice(5).trim()));
          } catch {
            /* ignore */
          }
        }
      }
    } catch {
      entry.healthy = false;
      if (entry.stopped || entry.refCount <= 0) break;
      await new Promise((r) => setTimeout(r, backoff));
      backoff = Math.min(60000, backoff * 1.5);
    }
  }
  entry.healthy = false;
  entry.running = false;
}

export function subscribeJobEventStream({ acNo, domains, listener, enabled = true }) {
  if (!JOB_SSE_ENABLED || !enabled || !acNo) {
    return { unsubscribe: () => {}, healthy: () => false, sseEnabled: JOB_SSE_ENABLED };
  }
  const key = streamKey(acNo, domains);
  let entry = connections.get(key);
  if (!entry) {
    entry = {
      acNo,
      domains,
      listeners: new Set(),
      refCount: 0,
      stopped: false,
      healthy: false,
      running: false,
      controller: null,
      coalesceTimer: null,
      coalescePending: null,
    };
    connections.set(key, entry);
  }
  entry.listeners.add(listener);
  entry.refCount += 1;
  entry.stopped = false;
  if (!entry.running) {
    entry.running = true;
    void runConnection(entry);
  }
  return {
    unsubscribe: () => {
      entry.listeners.delete(listener);
      entry.refCount = Math.max(0, entry.refCount - 1);
      if (entry.refCount === 0) {
        entry.stopped = true;
        flushCoalesced(entry);
        entry.controller?.abort();
        connections.delete(key);
      }
    },
    healthy: () => Boolean(entry.healthy),
    sseEnabled: JOB_SSE_ENABLED,
  };
}