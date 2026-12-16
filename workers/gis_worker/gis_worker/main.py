"""CLI entrypoint for the standalone Railway-deployable GIS Worker Service."""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import text

# Ensure backend app package is importable when running outside Docker
_ROOT = Path(__file__).resolve().parents[3]
_BACKEND = _ROOT / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from electoral_db import DatabaseSettings, create_runtime  # noqa: E402
from .orchestrator import GisWorkerOrchestrator  # noqa: E402


async def _run_daemon(*, once: bool = False) -> int:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(message)s")
    settings = DatabaseSettings.from_environment()
    if settings is None:
        raise RuntimeError("DATABASE_URL must be configured for GIS Worker")
    runtime = create_runtime(settings)
    orchestrator = GisWorkerOrchestrator(runtime)

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, lambda: setattr(orchestrator, "stopping", True))
        except NotImplementedError:
            pass

    try:
        async with runtime.engine.connect():
            pass
        if once:
            await orchestrator.upsert_heartbeat("online")
            await orchestrator.claim_and_run_once()
            await orchestrator.upsert_heartbeat("stopped")
        else:
            await orchestrator.run()
    finally:
        await orchestrator.ai_factory.close()
        await runtime.dispose()
    return 0


async def _healthcheck() -> int:
    settings = DatabaseSettings.from_environment()
    if settings is None:
        return 1
    runtime = create_runtime(settings)
    try:
        async with runtime.read_only_session() as s:
            ok = await s.scalar(
                text(
                    "SELECT count(*) FROM public.gis_worker_heartbeats "
                    "WHERE status='online' AND last_heartbeat_at > now() - interval '60 seconds'"
                )
            )
            return 0 if int(ok or 0) > 0 else 1
    finally:
        await runtime.dispose()


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Dedicated GIS Worker Service")
    parser.add_argument("--once", action="store_true", help="Claim and run one job then exit")
    parser.add_argument("--healthcheck", action="store_true", help="Exit 0 if an active worker heartbeat is present")
    args = parser.parse_args()
    if args.healthcheck:
        return asyncio.run(_healthcheck())
    return asyncio.run(_run_daemon(once=args.once))


if __name__ == "__main__":
    sys.exit(main())
