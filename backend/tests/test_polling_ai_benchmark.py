"""Bounded synthetic benchmark; live calls opt in, never reads a database URL."""
import json
import os
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from dotenv import dotenv_values
from app.root_admin.services.gis_integrity.ai_providers import AiConfig, AiProviderFactory, AiCallResult
from app.root_admin.services.polling_identity.ai_batch import BatchInterpreter, ProviderPaused
from app.root_admin.services.polling_identity.ai_contract import IdentityBatchOutput, context_for
from backend.tests.test_polling_ai_batch import result

SAMPLES = [
    "PRIMARY SCHOOL RAMPUR", "प्राथमिक विद्यालय कमरा २ रामपुर",
    "PRIMRY SCHOOL ROOM NO 2 RAMPUR", "PRATHMIK VIDHALAYA KAMRA 1 SAIDPURA",
    "GOVT INTER COLLEGE EAST WING", "राजकीय इंटर कॉलेज पूर्वी कक्ष",
    "प्रा० विद्यालय रामपुर ROOM 3", "KO FO KY DZOLAO 1 XQTTJIQJ",
    "COMMUNITY HALL", "SCHOOL ROOM 1 ROOM 2 RAMPUR",
]


class BenchmarkTests(unittest.IsolatedAsyncioTestCase):
    async def test_batch_request_counts(self):
        measurements = []
        records = [{"ac_no": 11, "ps_id": i+1, "station_name": SAMPLES[i % len(SAMPLES)]} for i in range(100)]
        for size in (1, 10, 20, 50):
            factory = AsyncMock()
            factory.config = AiConfig.from_env()
            async def invoke(system, user, **kwargs):
                return AiCallResult(provider="gemini", model="offline", ok=True, parsed=IdentityBatchOutput.model_validate({"results": [result(r["record_id"]) for r in json.loads(user)["records"]]}))
            factory.invoke_with_retry.side_effect = invoke
            engine = BatchInterpreter(factory, batch_size=size)
            start = time.perf_counter()
            for batch in engine.batches(records):
                await engine.interpret(batch)
            measurements.append({"batch_size": size, "records": 100, "requests": engine.metrics["api_requests"], "seconds": round(time.perf_counter()-start, 4), "accuracy": None, "kind": "mock transport only"})
        self.assertLess(measurements[2]["requests"], measurements[0]["requests"])
        Path("docs/polling-ai-upgrade/mock-benchmark.json").write_text(json.dumps(measurements, indent=2))

    @unittest.skipUnless(os.getenv("POLLING_AI_LIVE_BENCHMARK") == "1", "Live provider probe requires explicit opt-in")
    async def test_live_probe(self):
        # Import ONLY provider settings; never load DATABASE_URL from these files.
        values = dotenv_values("workers/gis_worker/.env")
        for key in ("GEMINI_API_KEYS", "GEMINI_API_KEY", "GEMINI_MODEL"):
            if values.get(key):
                os.environ[key] = values[key]
        os.environ.update(GIS_AI_PROVIDER="gemini", GIS_AI_ENABLED="true", GIS_AI_FALLBACK_ENABLED="false", GEMINI_RPM="5")
        factory = AiProviderFactory(AiConfig.from_env())
        report = {"dataset": "synthetic multilingual fixtures; not an expert-labelled AC benchmark", "measurements": []}
        try:
            for size in (10, 20, 50):
                records = [{"ac_no": 11, "ps_id": i+1, "station_name": SAMPLES[i % len(SAMPLES)]} for i in range(size)]
                engine = BatchInterpreter(factory, batch_size=size, max_cost_usd=.15, max_tokens=100000, deadline_seconds=90)
                start = time.perf_counter()
                try:
                    outputs = {}
                    for batch in engine.batches(records):
                        outputs.update(await engine.interpret(batch))
                    report["measurements"].append({"size": size, "seconds": round(time.perf_counter()-start, 3), "metrics": engine.metrics,
                        "results": {rid: r.model_dump() for rid, r in outputs.items()}})
                except ProviderPaused:
                    report["blocked"] = "Provider quota/rate limit; probe stopped without rotating to bypass quota"
                    report["diagnostics"] = factory.diagnostics()
                    break
        finally:
            await factory.close()
            Path("docs/polling-ai-upgrade/live-benchmark.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
