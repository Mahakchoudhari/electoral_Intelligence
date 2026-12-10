from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - optional when process env is preloaded
    load_dotenv = None

if load_dotenv is not None:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
