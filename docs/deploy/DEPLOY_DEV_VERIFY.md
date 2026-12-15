# Railway development — post-deploy verification checklist

**Scope:** NEW_PRE_PROD + Railway `development` branch only. Do not run against FINAL_PROD or local verification DBs.

## Preconditions

- [ ] `GET /health` on Analytics: `job_queue.backend` = `redis`, `enabled` = `true`
- [ ] GIS worker heartbeats present (`python -m gis_worker.main --healthcheck` in Railway logs or one-off shell)
- [ ] Frontend built with `VITE_JOB_SSE=1` and correct `VITE_API_URL`
- [ ] Browser Network tab shows `GET /api/root-admin/job-stream` → **200** while Root Admin session is open

## Root Admin jobs (record IDs)

| Job type | Submitted (Y/N) | Job ID | Completed (Y/N) | Notes |
|----------|-----------------|--------|-----------------|-------|
| GIS Integrity (AC audit) | | | | |
| Polling Identity | | | | |

## Sign-off

- Deployer:
- Date (UTC):
- Git revision deployed: