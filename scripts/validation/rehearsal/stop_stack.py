"""Stop Phase 5 rehearsal services started by stack.py."""
from __future__ import annotations

import json
import os
import signal
from pathlib import Path

from electoral_db.baseline import ROOT

PRIVATE = ROOT / ".phase5-private"


def main() -> None:
    settings_path = PRIVATE / "settings.json"
    if not settings_path.exists():
        print('{"status":"PASS","detail":"no settings"}')
        return
    settings = json.loads(settings_path.read_text())
    stopped = []
    for name, pid in (settings.get("pids") or {}).items():
        try:
            os.kill(pid, signal.SIGTERM)
            stopped.append({"name": name, "pid": pid, "status": "signaled"})
        except ProcessLookupError:
            stopped.append({"name": name, "pid": pid, "status": "already_gone"})
    print(json.dumps({"status": "PASS", "stopped": stopped}))


if __name__ == "__main__":
    main()
