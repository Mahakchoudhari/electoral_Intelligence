"""Authoritative defaults for new polling identity correction jobs."""

STRATEGY = "adaptive_ai"
PROVIDER = "openai"
MODEL = "gpt-6-luna"
MAX_BATCH_SIZE = 30
LEGACY_MAX_BATCH_SIZE = 10
MAX_CONCURRENCY = 3
MAX_PROMPT_CHARS = 18000
BATCH_TIMEOUT_SECONDS = 90.0
MAX_TRANSIENT_RETRIES = 2
MAX_TOKENS = 10_000_000
MAX_COST_USD = 0.50
DEADLINE_SECONDS = 3600


def public_defaults():
    return {
        "strategy": STRATEGY,
        "provider": PROVIDER,
        "model": MODEL,
        "max_batch_size": MAX_BATCH_SIZE,
        "max_concurrency": MAX_CONCURRENCY,
        "max_prompt_chars": MAX_PROMPT_CHARS,
        "batch_timeout_seconds": BATCH_TIMEOUT_SECONDS,
        "max_transient_retries": MAX_TRANSIENT_RETRIES,
        "max_tokens": MAX_TOKENS,
        "max_cost_usd": MAX_COST_USD,
        "deadline_seconds": DEADLINE_SECONDS,
        "legacy_encoding_repair": True,
        "hindi_to_english": True,
        "verify_uncertain_only": True,
        "response_cache": True,
        "checkpoint_resume": True,
        "auto_apply": False,
    }
