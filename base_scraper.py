"""
base_scraper.py
---------------
Abstract base class for all Kenya Political Intelligence Platform scrapers.
Every scraper inherits this. Handles: user-agent rotation, rate limiting,
exponential back-off, robots.txt compliance, MD5 dedup, DB writes.

Production note: Deploy on a server with a real IP (Render/Railway).
Many Kenyan news sites see residential/VPS IPs as normal browser traffic.
Datacenter IPs from AWS us-east-1 are more likely to be soft-blocked.
Use a server in the EU or Africa region if possible (Hetzner, DigitalOcean AMS).
"""

import json
import hashlib
import logging
import random
import time
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Optional
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup
from sqlalchemy.orm import Session

from backend.database import SessionLocal, ScrapedPost

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 12 real desktop user-agent strings (Chrome + Firefox, mixed OS)
# Rotate to avoid fingerprinting by a static UA.
# Update these every 3–6 months as browser versions age out.
# ---------------------------------------------------------------------------
DESKTOP_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.7; rv:132.0) Gecko/20100101 Firefox/132.0",
    "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:132.0) Gecko/20100101 Firefox/132.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
]

MOBILE_USER_AGENTS = [
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
]

# ---------------------------------------------------------------------------
# Realistic browser headers that accompany the UA string.
# Sites do TLS/header fingerprinting. Missing Accept-Language is a red flag.
# ---------------------------------------------------------------------------
BASE_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,sw;q=0.8",  # Kenya is English + Swahili
    "Accept-Encoding": "gzip, deflate, br",
    "DNT": "1",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Cache-Control": "max-age=0",
}


class BaseScraper(ABC):
    """
    Abstract base. Subclasses implement:
      - source_name   (str)   e.g. "kenyans"
      - source_type   (str)   e.g. "news_site" | "twitter" | "youtube" | "blog"
      - base_url      (str)
      - scrape()      → list[dict]  raw articles/posts
    """

    source_name: str = ""
    source_type: str = "news_site"
    base_url: str = ""

    # Per-domain rate: seconds between requests (min, max) — randomised.
    # Kenyan news sites have modest infrastructure. 3-6s is polite and safe.
    RATE_LIMIT_RANGE = (3.0, 6.0)

    # How many times to retry a failed HTTP request before giving up.
    MAX_RETRIES = 4

    # Consecutive failures before scheduler marks this scraper dead.
    MAX_CONSECUTIVE_FAILURES = 3

    # Prefer desktop layouts for selector stability on news and blog sites.
    ALLOW_MOBILE_USER_AGENTS = False

    def __init__(self):
        self.consecutive_failures = 0
        self._robots_cache: dict[str, RobotFileParser] = {}
        self.client = self._build_client()

    # ------------------------------------------------------------------
    # HTTP client
    # ------------------------------------------------------------------

    def _build_client(self) -> httpx.Client:
        """httpx Client with a random UA, realistic headers, and timeouts."""
        headers = {**BASE_HEADERS, "User-Agent": random.choice(self._user_agent_pool())}
        return httpx.Client(
            headers=headers,
            timeout=httpx.Timeout(connect=10.0, read=30.0, write=10.0, pool=5.0),
            follow_redirects=True,
            # Limit connections to avoid overwhelming small servers.
            limits=httpx.Limits(max_connections=5, max_keepalive_connections=2),
        )

    def _user_agent_pool(self) -> list[str]:
        if self.ALLOW_MOBILE_USER_AGENTS:
            return DESKTOP_USER_AGENTS + MOBILE_USER_AGENTS
        return DESKTOP_USER_AGENTS

    def _rotate_ua(self):
        """Call between requests to rotate the User-Agent header."""
        self.client.headers["User-Agent"] = random.choice(self._user_agent_pool())

    # ------------------------------------------------------------------
    # Robots.txt compliance
    # ------------------------------------------------------------------

    def _is_allowed(self, url: str) -> bool:
        """
        Check robots.txt for this URL. Cache per domain.
        Returns True if crawling is allowed (or robots.txt unreachable).
        """
        from urllib.parse import urlparse
        parsed = urlparse(url)
        domain = f"{parsed.scheme}://{parsed.netloc}"
        if domain not in self._robots_cache:
            rp = RobotFileParser()
            rp.set_url(f"{domain}/robots.txt")
            try:
                rp.read()
            except Exception:
                # If robots.txt is unreachable, be permissive (standard practice).
                pass
            self._robots_cache[domain] = rp
        ua = self.client.headers.get("User-Agent", "*")
        return self._robots_cache[domain].can_fetch(ua, url)

    # ------------------------------------------------------------------
    # Rate limiting
    # ------------------------------------------------------------------

    def _wait(self):
        """Sleep a random interval within RATE_LIMIT_RANGE."""
        delay = random.uniform(*self.RATE_LIMIT_RANGE)
        time.sleep(delay)

    # ------------------------------------------------------------------
    # HTTP fetch with retry + exponential back-off
    # ------------------------------------------------------------------

    def fetch(self, url: str, **kwargs) -> Optional[httpx.Response]:
        """
        Fetch a URL with:
          - robots.txt check
          - random UA rotation
          - rate-limit sleep
          - exponential back-off on errors
        Returns Response or None on complete failure.
        """
        if not self._is_allowed(url):
            logger.warning(f"[{self.source_name}] robots.txt disallows: {url}")
            return None

        self._rotate_ua()
        self._wait()

        for attempt in range(1, self.MAX_RETRIES + 1):
            try:
                resp = self.client.get(url, **kwargs)
                if resp.status_code == 200:
                    self.consecutive_failures = 0
                    return resp
                elif resp.status_code == 429:
                    # Rate limited — back off hard.
                    wait = 60 * attempt
                    logger.warning(f"[{self.source_name}] 429 rate-limited. Waiting {wait}s")
                    time.sleep(wait)
                elif resp.status_code in (403, 401):
                    logger.warning(f"[{self.source_name}] {resp.status_code} on {url} — may be blocked")
                    return None
                elif resp.status_code in (503, 502, 504):
                    wait = (2 ** attempt) + random.uniform(0, 2)
                    logger.warning(f"[{self.source_name}] {resp.status_code}. Retry {attempt}/{self.MAX_RETRIES} in {wait:.1f}s")
                    time.sleep(wait)
                else:
                    logger.warning(f"[{self.source_name}] HTTP {resp.status_code} on {url}")
                    return None
            except (httpx.ConnectTimeout, httpx.ReadTimeout) as e:
                wait = (2 ** attempt) + random.uniform(0, 2)
                logger.warning(f"[{self.source_name}] Timeout attempt {attempt}: {e}. Retry in {wait:.1f}s")
                time.sleep(wait)
            except httpx.RequestError as e:
                logger.error(f"[{self.source_name}] Request error: {e}")
                return None

        self.consecutive_failures += 1
        logger.error(f"[{self.source_name}] All {self.MAX_RETRIES} retries failed for {url}")
        return None

    def fetch_dynamic_html(
        self,
        url: str,
        *,
        wait_until: str = "domcontentloaded",
        timeout_ms: int = 15000,
        extra_wait: float = 1.5,
    ) -> Optional[str]:
        """
        Fetch a page with Playwright for JS-rendered or anti-bot-sensitive pages.
        Returns page HTML or None if Playwright is unavailable or the load fails.
        """
        if not self._is_allowed(url):
            logger.warning(f"[{self.source_name}] robots.txt disallows dynamic fetch: {url}")
            return None

        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            logger.info(f"[{self.source_name}] Playwright not installed; skipping dynamic fetch for {url}")
            return None

        stealth_sync = None
        try:
            from playwright_stealth import stealth_sync as _stealth_sync
            stealth_sync = _stealth_sync
        except ImportError:
            pass

        self._rotate_ua()
        self._wait()

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=True,
                    args=[
                        "--no-sandbox",
                        "--disable-blink-features=AutomationControlled",
                        "--disable-dev-shm-usage",
                        "--disable-gpu",
                    ],
                )
                context = browser.new_context(
                    user_agent=self.client.headers.get("User-Agent", random.choice(self._user_agent_pool())),
                    locale="en-US",
                    viewport={"width": 1280, "height": 800},
                    extra_http_headers={"Accept-Language": "en-US,en;q=0.9,sw;q=0.8"},
                )
                page = context.new_page()
                if stealth_sync:
                    stealth_sync(page)
                page.goto(url, wait_until=wait_until, timeout=timeout_ms)
                if extra_wait > 0:
                    time.sleep(extra_wait)
                html = page.content()
                browser.close()
                return html
        except Exception as exc:
            logger.warning(f"[{self.source_name}] Dynamic fetch failed for {url}: {exc}")
            return None

    def fetch_dynamic_soup(self, url: str, **kwargs) -> Optional[BeautifulSoup]:
        """Convenience wrapper around dynamic HTML fetch."""
        html = self.fetch_dynamic_html(url, **kwargs)
        if not html:
            return None
        return BeautifulSoup(html, "html.parser")

    def extract_json_ld_links(
        self,
        soup: BeautifulSoup,
        *,
        allowed_domain: str,
        allowed_paths: tuple[str, ...] = (),
    ) -> list[str]:
        """
        Extract article-like URLs from JSON-LD blocks.
        Useful when visible anchors are sparse but structured data is present.
        """
        urls: list[str] = []
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string or "")
            except Exception:
                continue

            items = data if isinstance(data, list) else [data]
            for item in items:
                if not isinstance(item, dict):
                    continue

                candidates = []
                url_value = item.get("url")
                if isinstance(url_value, str):
                    candidates.append(url_value)

                main_entity = item.get("mainEntityOfPage")
                if isinstance(main_entity, str):
                    candidates.append(main_entity)
                elif isinstance(main_entity, dict):
                    main_url = main_entity.get("@id") or main_entity.get("url")
                    if isinstance(main_url, str):
                        candidates.append(main_url)

                for candidate in candidates:
                    if allowed_domain not in candidate:
                        continue
                    if allowed_paths and not any(path in candidate for path in allowed_paths):
                        continue
                    if candidate not in urls:
                        urls.append(candidate)
        return urls

    # ------------------------------------------------------------------
    # Deduplication
    # ------------------------------------------------------------------

    @staticmethod
    def md5(text: str) -> str:
        return hashlib.md5(text.strip().encode("utf-8")).hexdigest()

    # ------------------------------------------------------------------
    # Database persistence
    # ------------------------------------------------------------------

    def save_posts(self, posts: list[dict]) -> int:
        """
        Write scraped posts to PostgreSQL. Skips duplicates (content_hash UNIQUE).
        Returns count of new posts saved.
        """
        saved = 0
        db: Session = SessionLocal()
        seen_hashes: set[str] = set()
        seen_urls: set[str] = set()
        try:
            for post in posts:
                content_hash = self.md5(post.get("text", ""))
                url = post.get("url", "")

                # Skip duplicates produced within the same scrape run before commit.
                if content_hash in seen_hashes or url in seen_urls:
                    continue

                # Check if already exists (cheaper than catching IntegrityError every time)
                exists = db.query(ScrapedPost).filter_by(content_hash=content_hash).first()
                if exists:
                    continue
                if url:
                    url_exists = db.query(ScrapedPost).filter_by(url=url).first()
                    if url_exists:
                        continue

                record = ScrapedPost(
                    source=self.source_name,
                    source_type=self.source_type,
                    text=post.get("text", ""),
                    url=url,
                    scraped_at=datetime.utcnow(),
                    published_at=post.get("published_at"),
                    language=post.get("language", "en"),
                    content_hash=content_hash,
                    is_processed=False,
                )
                db.add(record)
                seen_hashes.add(content_hash)
                if url:
                    seen_urls.add(url)
                saved += 1
            db.commit()
        except Exception as e:
            db.rollback()
            saved = 0
            logger.error(f"[{self.source_name}] DB save error: {e}")
        finally:
            db.close()
        logger.info(f"[{self.source_name}] Saved {saved} new posts.")
        return saved

    # ------------------------------------------------------------------
    # Entry point called by APScheduler
    # ------------------------------------------------------------------

    def run(self) -> int:
        """Scrape and save. Returns number of new posts saved."""
        logger.info(f"[{self.source_name}] Starting scrape run...")
        try:
            posts = self.scrape()
            return self.save_posts(posts)
        except Exception as e:
            self.consecutive_failures += 1
            logger.error(f"[{self.source_name}] Scrape run failed: {e}", exc_info=True)
            return 0

    def health_check(self) -> dict:
        """
        Run the scraper without saving and return a compact diagnostic summary.
        Useful for checking whether selectors and extraction still work.
        """
        logger.info(f"[{self.source_name}] Starting health check...")
        try:
            posts = self.scrape()
            preview = []
            for post in posts[:3]:
                text = (post.get("text") or "").strip()
                preview.append(
                    {
                        "url": post.get("url", ""),
                        "text_length": len(text),
                        "published_at": str(post.get("published_at")) if post.get("published_at") else None,
                    }
                )
            return {
                "source": self.source_name,
                "ok": True,
                "post_count": len(posts),
                "preview": preview,
            }
        except Exception as e:
            logger.error(f"[{self.source_name}] Health check failed: {e}", exc_info=True)
            return {
                "source": self.source_name,
                "ok": False,
                "post_count": 0,
                "preview": [],
                "error": str(e),
            }

    # ------------------------------------------------------------------
    # Subclasses must implement
    # ------------------------------------------------------------------

    @abstractmethod
    def scrape(self) -> list[dict]:
        """Return list of dicts: {text, url, published_at, language}"""
        raise NotImplementedError
