
import argparse
import logging
import os
import time

from .db import Database
from .service import Relay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Process one pass and exit.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    relay = Relay(Database(), "")
    interval = max(1, int(os.getenv("RELAY_POLL_SECONDS", "3")))
    logging.info("Surplus Relay worker started")
    while True:
        try:
            relay.tick()
        except Exception:
            if args.once:
                raise
            logging.exception("Worker pass failed. Retrying after the polling interval.")
        if args.once:
            break
        time.sleep(interval)


if __name__ == "__main__":
    main()
