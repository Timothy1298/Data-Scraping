"""
scraper_cli.py
--------------
Command-line entrypoint for the scraper system.

This CLI can list available sources, run one or more scrapers once, or start the
APScheduler orchestrator.
"""

import argparse
import json
import logging
import sys

from scraper_orchestrator import (
    get_scraper_names,
    run_scraper_health_checks,
    run_scrapers,
    start_scheduler,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Kenya political intelligence scrapers")
    parser.add_argument(
        "--list",
        action="store_true",
        help="List all available scraper sources",
    )
    parser.add_argument(
        "--source",
        type=str,
        help="Comma-separated source names to run once, or 'all' to run every configured scraper",
    )
    parser.add_argument(
        "--schedule",
        action="store_true",
        help="Start the APScheduler orchestrator and run scrapers on schedule",
    )
    parser.add_argument(
        "--run-immediately",
        action="store_true",
        help="When scheduling, also run all jobs immediately before waiting for the next interval",
    )
    parser.add_argument(
        "--health-check",
        action="store_true",
        help="Run scrapers without saving and print extraction diagnostics",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    available = get_scraper_names()

    if args.list:
        print("Available scraper sources:")
        for name in available:
            print(f"  - {name}")
        return 0

    if args.schedule:
        start_scheduler(run_immediately=args.run_immediately)
        return 0

    if args.source:
        source_names = [name.strip() for name in args.source.split(",") if name.strip()]
        if not source_names:
            print("No source names provided.")
            return 1
        if "all" in source_names:
            source_names = available
        invalid = [name for name in source_names if name not in available]
        if invalid:
            print(f"Invalid source(s): {', '.join(invalid)}")
            print("Use --list to see the available sources.")
            return 1
        if args.health_check:
            results = run_scraper_health_checks(source_names)
            print(json.dumps(results, indent=2))
            return 0
        results = run_scrapers(source_names)
        for name, count in results.items():
            print(f"{name}: {count} new posts")
        return 0

    print("No action specified. Use --list, --source, --health-check, or --schedule.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
