"""Start a worker: uv run python -m filemind_worker

Configure with FILEMIND_WORKER_* environment variables or worker/.env (see .env.example).
Ctrl+C once: finish the current task, then exit. Ctrl+C twice: give the task back and exit.
"""

import logging
import signal
import sys

from filemind_worker.agent import Agent, TokenRejected
from filemind_worker.config import Settings


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per poll is noise
    agent = Agent(Settings())

    def on_signal(signum: int, frame: object) -> None:
        if agent.stop.is_set():
            raise KeyboardInterrupt
        logging.info("Stopping after the current task. Press Ctrl+C again to stop now.")
        agent.stop.set()

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    try:
        agent.run()
    except TokenRejected:
        logging.error("The server rejected the worker token. Ask an admin for a new one.")
        return 1
    except KeyboardInterrupt:
        logging.info("Stopped.")
    finally:
        agent.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
