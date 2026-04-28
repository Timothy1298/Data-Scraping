"""
scraper_orchestrator.py
----------------------
APScheduler-based orchestrator for scraper jobs.

This module dynamically loads scraper modules from the local repository and
schedules them on fixed intervals. It is intentionally package-agnostic so it
can work even if the repository is not installed as a normal Python package.
"""

import logging
import sys
from datetime import datetime
from pathlib import Path
from types import ModuleType

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.interval import IntervalTrigger

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")

ROOT = Path(__file__).resolve().parent
PACKAGE_NAME = "scrapers"

SCRAPER_CONFIG = [
    ("standard", "scraper_standard", "StandardScraper", 60),
    ("nation", "scraper_nation", "NationScraper", 60),
    ("star", "scraper_star", "StarScraper", 60),
    ("tuko", "scraper_tuko", "TukoScraper", 30),
    ("kenyans", "scraper_kenyans", "KenyansScraper", 30),
    ("citizen", "scraper_citizen", "CitizenScraper", 60),
    ("twitter", "scraper_twitter", "TwitterScraper", 15),
    ("youtube", "scrapper_youtube", "YouTubeScraper", 720),
    ("the_elephant", "scraper_blogs", "ElephantScraper", 180),
    ("africa_uncensored", "scraper_blogs", "AfricaUncensoredScraper", 180),
    ("nyakundi", "scraper_blogs", "NyakundiScraper", 360),
]


def _ensure_package() -> ModuleType:
    if PACKAGE_NAME not in sys.modules:
        pkg = ModuleType(PACKAGE_NAME)
        pkg.__path__ = [str(ROOT)]
        sys.modules[PACKAGE_NAME] = pkg
    return sys.modules[PACKAGE_NAME]


def _load_module(module_name: str):
    full_name = f"{PACKAGE_NAME}.{module_name}"
    if full_name in sys.modules:
        return sys.modules[full_name]

    import importlib.util

    module_path = ROOT / f"{module_name}.py"
    if not module_path.exists():
        raise FileNotFoundError(f"Module file not found: {module_path}")

    _ensure_package()
    spec = importlib.util.spec_from_file_location(full_name, module_path, submodule_search_locations=[str(ROOT)])
    if not spec or not spec.loader:
        raise ImportError(f"Unable to load spec for {full_name}")

    module = importlib.util.module_from_spec(spec)
    sys.modules[full_name] = module
    spec.loader.exec_module(module)
    return module


def get_scraper_names() -> list[str]:
    return [name for name, _, _, _ in SCRAPER_CONFIG]


def get_scraper_class(source_name: str):
    matches = [cfg for cfg in SCRAPER_CONFIG if cfg[0] == source_name]
    if not matches:
        raise ValueError(f"Unknown scraper source: {source_name}")
    _, module_name, class_name, _ = matches[0]
    module = _load_module(module_name)
    return getattr(module, class_name)


def run_scraper(source_name: str) -> int:
    scraper_class = get_scraper_class(source_name)
    scraper = scraper_class()
    logger.info(f"[{source_name}] Running scraper... ")
    new_posts = scraper.run()
    logger.info(f"[{source_name}] Completed. New posts saved: {new_posts}")
    return new_posts


def run_scraper_health_check(source_name: str) -> dict:
    scraper_class = get_scraper_class(source_name)
    scraper = scraper_class()
    logger.info(f"[{source_name}] Running health check... ")
    result = scraper.health_check()
    logger.info(
        f"[{source_name}] Health check completed. "
        f"ok={result.get('ok')} extracted={result.get('post_count', 0)}"
    )
    return result


def run_scrapers(source_names: list[str]) -> dict[str, int]:
    results = {}
    for name in source_names:
        try:
            results[name] = run_scraper(name)
        except Exception as exc:
            logger.exception(f"[{name}] Failed to run scraper: {exc}")
            results[name] = 0
    return results


def run_scraper_health_checks(source_names: list[str]) -> dict[str, dict]:
    results = {}
    for name in source_names:
        try:
            results[name] = run_scraper_health_check(name)
        except Exception as exc:
            logger.exception(f"[{name}] Failed to run health check: {exc}")
            results[name] = {
                "source": name,
                "ok": False,
                "post_count": 0,
                "preview": [],
                "error": str(exc),
            }
    return results


def start_scheduler(run_immediately: bool = False):
    scheduler = BlockingScheduler(timezone="UTC")

    for source_name, _, _, interval_minutes in SCRAPER_CONFIG:
        scheduler.add_job(
            func=lambda name=source_name: run_scraper(name),
            trigger=IntervalTrigger(minutes=interval_minutes),
            id=source_name,
            name=f"Scrape {source_name}",
            max_instances=1,
            replace_existing=True,
            next_run_time=datetime.utcnow() if run_immediately else None,
        )
        logger.info(f"Scheduled {source_name} every {interval_minutes} minutes")

    logger.info("Starting scraper scheduler...")
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Scheduler stopped by user")


if __name__ == "__main__":
    start_scheduler(run_immediately=True)
