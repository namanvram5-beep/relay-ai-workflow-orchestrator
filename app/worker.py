"""Worker process: `python -m app.worker`. Safe to kill -9 at any moment."""

import logging
import signal
import threading

from app import config
from app.ai import default_provider
from app.db import init_db
from app.engine import Engine
from app.seed import load_seeds

log = logging.getLogger("relay.worker")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # step-level logs below are more useful
    log.info("config: %s", config.describe())
    init_db()
    load_seeds()

    # No fallback: an invalid provider config raises here and the worker exits
    # (visible in `docker compose ps` / logs). An unreachable provider is logged
    # loudly; AI steps will then fail visibly in their traces, never silently
    # switch to the heuristic.
    provider = default_provider()
    st = provider.status()
    if st["reachable"] and st["model_available"]:
        log.info("AI provider ready: %s model=%s endpoint=%s", st["provider"], st["model"], st["endpoint"])
    else:
        log.error("AI provider NOT ready: %s model=%s endpoint=%s error=%s (AI steps will fail until it is)",
                  st["provider"], st["model"], st["endpoint"], st["error"])

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    Engine(provider=provider).run_forever(stop)


if __name__ == "__main__":
    main()
