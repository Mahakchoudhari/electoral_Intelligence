import assert from "node:assert/strict";
import { mock, test } from "node:test";
import { validateGeoJsonGeometry } from "../src/modules/root-admin/services/geometryValidation.js";

let actor = "test-user-a";
let calls = [];
let mapData = { villages: { type: "FeatureCollection", features: [] } };
let signals = [];
mock.module("../src/app/config/env.js", { exports: {
  ANALYTICS_API_URL: "http://test-api", buildAnalyticsApiUrl: (path) => `http://test-api${path}`,
  getAnalyticsGraphqlUrl: () => "http://test-api/graphql",
} });
mock.module("../src/shared/auth/sessionKeys.js", { exports: {
  readRegularUserToken: () => actor, readRootAdminToken: () => "test-admin",
} });
mock.module("../src/shared/api/httpClient.js", { exports: {
  requestJson: async (url, options) => {
    calls.push(url);
    signals.push(options.signal);
    return url.endsWith("/graphql") ? { data: mapData } : {
      boundary: { objectid: 1217, ac_no: 6, version_no: 0 }, writable: true,
    };
  },
} });
const { getBoundaryById } = await import("../src/modules/root-admin/services/api/gisApi.js");
const { listConstituencyOptions } = await import("../src/modules/root-admin/services/api/geographyApi.js");
const { graphqlRequest } = await import("../src/modules/analytics/services/analyticsApi.js");
const villageQuery = "query ($acNo: String!) { villages(acNo: $acNo) }";

test("editor detail does not wait for paginated dropdown requests", async () => {
  calls = [];
  const detail = await getBoundaryById(1217);
  assert.equal(detail.boundary.objectid, 1217);
  assert.equal(calls.length, 1);
  assert.match(calls[0], /boundaries\/1217\?include_geojson=full$/);
});

test("constituency dropdown uses one metadata request without paging", async () => {
  calls = [];
  await listConstituencyOptions();
  assert.deepEqual(calls, ["http://test-api/api/root-admin/constituencies/options"]);
});

test("map cache reuses repeated reads but is isolated by user and query variables", async () => {
  calls = [];
  await graphqlRequest(villageQuery, { acNo: "6" });
  await graphqlRequest(villageQuery, { acNo: "6" });
  assert.equal(calls.length, 1);
  await graphqlRequest(villageQuery, { acNo: "5" });
  assert.equal(calls.length, 2);
  actor = "test-user-b";
  await graphqlRequest(villageQuery, { acNo: "6" });
  assert.equal(calls.length, 3);
});

test("editor and map requests carry cancellation signals to fetch", async () => {
  signals = [];
  const controller = new AbortController();
  await getBoundaryById(1217, { signal: controller.signal });
  await graphqlRequest(villageQuery, { acNo: "9" }, { signal: controller.signal });
  assert.deepEqual(signals, [controller.signal, controller.signal]);
});

test("map reads expire so later visits fetch fresh geography", async () => {
  let now = 1000000;
  const clock = mock.method(Date, "now", () => now);
  try {
    calls = [];
    await graphqlRequest(villageQuery, { acNo: "8" });
    await graphqlRequest(villageQuery, { acNo: "8" });
    assert.equal(calls.length, 1);
    now += 15001;
    await graphqlRequest(villageQuery, { acNo: "8" });
    assert.equal(calls.length, 2);
  } finally {
    clock.mock.restore();
  }
});

test("poll results and oversized maps are not retained in the map cache", async () => {
  calls = [];
  const query = 'query { pollResults(level: "ac") }';
  await graphqlRequest(query);
  await graphqlRequest(query);
  assert.equal(calls.length, 2);
  mapData = { villages: { value: "x".repeat(1100000) } };
  await graphqlRequest(villageQuery, { acNo: "100" });
  await graphqlRequest(villageQuery, { acNo: "100" });
  assert.equal(calls.length, 4);
});

test("large rings stay unchanged and require server topology validation", () => {
  const ring = Array.from({ length: 50000 }, (_, i) => {
    const angle = i * 2 * Math.PI / 50000;
    return [77 + 0.01 * Math.cos(angle), 29 + 0.01 * Math.sin(angle)];
  });
  ring.push(ring[0]);
  const geometry = { type: "Polygon", coordinates: [ring] };
  const before = JSON.stringify(geometry);
  const start = performance.now();
  const result = validateGeoJsonGeometry(geometry);
  assert.equal(result.valid, true);
  assert.equal(result.topologyChecked, false);
  assert.equal(result.vertexCount, 50000);
  assert.match(result.warnings.join(" "), /Validate \(server\)/);
  assert.equal(JSON.stringify(geometry), before);
  assert.ok(performance.now() - start < 2000, "large-ring checks must stay bounded");
});

test("small self-intersecting rings are still rejected locally", () => {
  const result = validateGeoJsonGeometry({ type: "Polygon", coordinates: [
    [[77, 29], [77.02, 29.02], [77, 29.02], [77.02, 29], [77, 29]],
  ] });
  assert.equal(result.valid, false);
  assert.ok(result.errors.some((error) => error.includes("self-intersecting")));
});
