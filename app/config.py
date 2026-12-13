"""Environment-driven configuration. Every value has a safe local default."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.getenv("RELAY_DATA_DIR", ROOT / "data"))


def _float(name: str, default: float) -> float:
    return float(os.getenv(name, default))


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, default))


# Persistence. SQLite for zero-setup local runs; Postgres in Docker.
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{ROOT / 'relay.db'}")

# Platform auth: a single demo bearer token (builder/operator/approver).
API_TOKEN = os.getenv("RELAY_API_TOKEN", "relay-demo-token")

# External world. Seed workflows hardcode http://localhost:9210; when the engine
# runs in a container the world lives elsewhere, so URLs with this prefix are
# rewritten to MOCK_WORLD_URL at execution time.
MOCK_WORLD_URL = os.getenv("MOCK_WORLD_URL", "http://localhost:9210").rstrip("/")
SEED_WORLD_PREFIX = "http://localhost:9210"

# Timeouts and retries for every external call (mock world and model provider).
# Outbound policy for http_request nodes (see app/egress.py).
# allowlist (default): only hosts in RELAY_EGRESS_ALLOWLIST (default: the mock world).
# public: allowlisted hosts plus any host resolving only to public IPs.
EGRESS_MODE = os.getenv("RELAY_EGRESS_MODE", "allowlist").lower()
EGRESS_ALLOWLIST = os.getenv("RELAY_EGRESS_ALLOWLIST")  # comma-separated host or host:port

# AI output: when the input that fed an AI node shows prompt-injection signals,
# free-text output fields (strings without enum/const) are withheld from
# downstream nodes. Bounded fields (enums) still drive branching.
AI_WITHHOLD_FREE_TEXT_ON_INJECTION = os.getenv("RELAY_AI_WITHHOLD_FREE_TEXT_ON_INJECTION", "true").lower() == "true"

HTTP_TIMEOUT_SECONDS = _float("RELAY_HTTP_TIMEOUT_SECONDS", 10.0)
AI_TIMEOUT_SECONDS = _float("RELAY_AI_TIMEOUT_SECONDS", 60.0)
DEFAULT_MAX_ATTEMPTS = _int("RELAY_DEFAULT_MAX_ATTEMPTS", 4)
BACKOFF_BASE_SECONDS = _float("RELAY_BACKOFF_BASE_SECONDS", 1.0)
BACKOFF_MAX_SECONDS = _float("RELAY_BACKOFF_MAX_SECONDS", 15.0)

# Worker queue leases. A crashed worker's job becomes claimable after the lease
# expires; a live worker heartbeats to keep it.
LEASE_SECONDS = _float("RELAY_LEASE_SECONDS", 15.0)
HEARTBEAT_SECONDS = _float("RELAY_HEARTBEAT_SECONDS", 5.0)
POLL_INTERVAL_SECONDS = _float("RELAY_POLL_INTERVAL_SECONDS", 0.5)

# AI provider adapter: "heuristic" (deterministic local stand-in, no network)
# or "openai" (any OpenAI-compatible endpoint: Ollama, Groq, Gemini, OpenAI,
# or scripts/mock_provider.py).
#
# The code default stays "heuristic" so tests and a bare checkout never need a
# model server. Deployments select the real model via environment (.env for
# docker compose: RELAY_AI_PROVIDER=openai). There is no runtime fallback.
AI_PROVIDER = os.getenv("RELAY_AI_PROVIDER", "heuristic").strip().lower()
AI_BASE_URL = os.getenv("RELAY_AI_BASE_URL", "http://localhost:11434/v1").strip().rstrip("/")
AI_API_KEY = os.getenv("RELAY_AI_API_KEY", "ollama")  # Ollama ignores it; required by hosted APIs
AI_MODEL = os.getenv("RELAY_AI_MODEL", "qwen2.5:1.5b").strip()

# Worker liveness for container healthchecks: the worker loop touches this file
# every iteration; unset = disabled.
WORKER_HEARTBEAT_FILE = os.getenv("RELAY_WORKER_HEARTBEAT_FILE") or None


def describe() -> dict:
    """Effective configuration without secrets (logged at startup, shown by /health)."""
    from urllib.parse import urlsplit

    db = urlsplit(DATABASE_URL)
    ai = urlsplit(AI_BASE_URL)
    return {
        "database": f"{db.scheme}://{db.hostname or ''}{':' + str(db.port) if db.port else ''}{db.path if db.scheme.startswith('sqlite') else ''}",
        "mock_world_url": MOCK_WORLD_URL,
        "ai_provider": AI_PROVIDER,
        "ai_model": AI_MODEL if AI_PROVIDER == "openai" else "heuristic-v1",
        "ai_endpoint": f"{ai.scheme}://{ai.hostname}{':' + str(ai.port) if ai.port else ''}" if AI_PROVIDER == "openai" else None,
        "egress_mode": EGRESS_MODE,
        "lease_seconds": LEASE_SECONDS,
    }
