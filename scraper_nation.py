"""
scraper_nation.py
-----------------
SITE: Daily Nation (nation.africa)
TECH: httpx + BeautifulSoup (primary) → Playwright stealth (fallback)
SCHEDULE: Every 60 minutes (Tier 2 in blueprint)

=== HOW THE SITE WORKS (as of 2025) ===
Nation.africa is Kenya's highest-circulation newspaper online.
It is served behind Cloudflare (Business/Enterprise tier).

>>> CLOUDFLARE REALITY ON NATION.AFRICA <<<
  - Nation uses Cloudflare with Bot Fight Mode enabled and Turnstile challenges.
  - From a fresh cloud/VPS IP: expect 403 or JS challenge on first requests.
  - From a "warmed up" IP (has fetched before without abuse): ~60-70% success
    with a clean httpx client + correct headers.
  - The site also uses a soft paywall on full article text after ~3 paragraphs,
    but the LISTING PAGES and article excerpts are fully public.

>>> PRACTICAL SCRAPING STRATEGY <<<
  1. httpx with rotating UA and full browser headers (primary).
  2. Detect Cloudflare challenge (HTML contains "Just a moment" / "_cf_chl_opt").
  3. If challenged, fall back to Playwright + playwright-stealth.
  4. Playwright with stealth patches passes Cloudflare Bot Fight Mode in ~85% of cases.
  5. Scrape listing pages only + excerpt text (avoids paywall, still gives enough
     political text for sentiment scoring).

>>> HTML STRUCTURE (nation.africa, 2025) <<<
  Listing page: /news/kenya/
    - Articles: <article class="teaser"> or <div class="media-body">
    - Title link: <h3 class="teaser__heading"> > <a>
    - Excerpt: <div class="teaser__text"> or <p class="teaser__lead">
    - Date: <time datetime="...">

  Full article (when accessible):
    - Body: <div class="article-body"> or <div class="body-copy">
    - Paywall div: <div class="premium-content"> — stop reading before this.

WHAT MIGHT BREAK:
  - Cloudflare config change (new challenge type).
  - Site redesign changing CSS classes.
  - Paywall extension to listing pages.
Fix: Re-inspect with DevTools, update selectors below.

DEPLOYMENT NOTE:
  - Deploy on Hetzner (EU/Finland) or DigitalOcean AMS. Nation's Cloudflare is
    configured to be less aggressive with EU residential-range IPs vs AWS us-east-1.
  - Rotate IPs monthly if budget allows.
"""

import logging
import time
from datetime import datetime
from typing import Optional

import requests
from bs4 import BeautifulSoup

from .base_scraper import BaseScraper

logger = logging.getLogger(__name__)

POLITICAL_KEYWORDS = [
    "ruto", "raila", "odinga", "uhuru", "kenyatta", "gachagua", "mudavadi",
    "wetangula", "karua", "parliament", "senate", "government", "county",
    "governor", "mp ", "mps ", "cabinet", "minister", "hustler", "azimio",
    "kenya kwanza", "jubilee", "odm", "election", "ballot", "vote", "tax",
    "finance bill", "budget", "protest", "maandamano", "police", "corruption",
    "iebc", "senator", "speaker", "political", "rally", "party", "coalition",
    "nomination", "ward", "subcounty", "cs ", "dp ", "president",
]

# Nation listing pages — politics and Kenya news sections
LISTING_URLS = [
    "https://nation.africa/kenya/news",
    "https://nation.africa/kenya/news/politics",
]

PAGES_PER_RUN = 2
MAX_ARTICLES_PER_RUN = 5


def _is_cloudflare_challenge(html: str) -> bool:
    """Detect Cloudflare challenge page."""
    lowered = html.lower()
    strong_indicators = [
        "attention required!",
        "sorry, you have been blocked",
        "just a moment",
        "_cf_chl_opt",
        "cf-browser-verification",
        "checking your browser",
        "challenge-running",
    ]
    return any(ind in lowered for ind in strong_indicators)


class NationScraper(BaseScraper):
    """
    Scraper for nation.africa.
    Uses listing-page title + excerpt extraction as the primary durable path,
    because live article pages are often Cloudflare-blocked while the news
    listing still exposes current politics cards publicly.
    """

    source_name = "nation"
    source_type = "news_site"
    base_url = "https://nation.africa"

    # Nation has heavy Cloudflare — longer delays to appear human
    RATE_LIMIT_RANGE = (6.0, 12.0)

    def scrape(self) -> list[dict]:
        posts = self._get_listing_posts()
        logger.info(f"[nation] Found {len(posts)} candidate listing posts")
        return posts[:MAX_ARTICLES_PER_RUN]

    # ------------------------------------------------------------------
    # Primary: httpx + BeautifulSoup
    # ------------------------------------------------------------------

    def _get_listing_posts(self) -> list[dict]:
        posts = []
        seen_urls = set()
        for listing_url in LISTING_URLS:
            html = self._fetch_listing_html(listing_url)
            if not html:
                continue

            if _is_cloudflare_challenge(html):
                logger.warning(f"[nation] Cloudflare challenge on {listing_url}")
                continue

            soup = BeautifulSoup(html, "html.parser")
            page_posts = self._parse_listing(soup)
            for post in page_posts:
                url = post["url"]
                if url in seen_urls:
                    continue
                seen_urls.add(url)
                posts.append(post)

        return posts

    def _parse_listing(self, soup: BeautifulSoup) -> list[dict]:
        """Parse politics stories from the Nation news listing page."""
        posts = []

        politics_section = None
        for section in soup.select("section.teasers-row"):
            header = section.select_one("h2.section-label")
            if header and "politics" in header.get_text(" ", strip=True).lower():
                politics_section = section
                break

        containers = []
        if politics_section:
            containers = politics_section.select("a[href*='/kenya/news/politics/']")
        else:
            containers = soup.select("a[href*='/kenya/news/politics/']")

        for link in containers:
            href = link.get("href", "").strip()
            if not href:
                continue

            title_tag = link.select_one("h3")
            excerpt_tag = link.select_one("p")
            topic_tag = link.select_one(".article-topic")
            date_tag = link.select_one(".date")

            title = " ".join(title_tag.get_text(" ", strip=True).split()) if title_tag else ""
            excerpt = " ".join(excerpt_tag.get_text(" ", strip=True).split()) if excerpt_tag else ""
            topic = " ".join(topic_tag.get_text(" ", strip=True).split()) if topic_tag else ""
            date_text = " ".join(date_tag.get_text(" ", strip=True).split()) if date_tag else ""

            if not title or len(title) < 10:
                continue

            full_text = " ".join(part for part in [title, excerpt, topic, date_text] if part).strip()
            if not any(kw in full_text.lower() for kw in POLITICAL_KEYWORDS):
                continue

            if not href.startswith("http"):
                href = self.base_url.rstrip("/") + href

            posts.append(
                {
                    "text": f"{title}. {excerpt}".strip()[:5000],
                    "url": href,
                    "published_at": None,
                    "language": "en",
                }
            )

        return posts

    def _fetch_listing_html(self, url: str) -> Optional[str]:
        """
        Nation currently returns richer listing HTML with requests than through
        the scraper's default httpx path, while article pages are often blocked.
        """
        if not self._is_allowed(url):
            logger.warning(f"[{self.source_name}] robots.txt disallows: {url}")
            return None

        self._rotate_ua()
        self._wait()

        headers = {
            "User-Agent": self.client.headers.get("User-Agent", "Mozilla/5.0"),
            "Accept-Language": "en-US,en;q=0.9,sw;q=0.8",
        }

        for attempt in range(1, self.MAX_RETRIES + 1):
            try:
                response = requests.get(url, headers=headers, timeout=30, allow_redirects=True)
                logger.info(
                    f"[nation/requests] GET {url} -> {response.status_code} "
                    f"(final: {response.url}, len: {len(response.text)})"
                )
                if response.status_code == 200:
                    return response.text
                if response.status_code in (401, 403):
                    logger.warning(f"[nation] {response.status_code} on {url} — may be blocked")
                    return None
                if response.status_code == 429:
                    wait = 60 * attempt
                    logger.warning(f"[nation] 429 rate-limited. Waiting {wait}s")
                    time.sleep(wait)
                    continue
                if response.status_code in (502, 503, 504):
                    wait = 2 ** attempt
                    logger.warning(f"[nation] {response.status_code} on {url}. Retry in {wait}s")
                    time.sleep(wait)
                    continue
                logger.warning(f"[nation] HTTP {response.status_code} on {url}")
                return None
            except requests.RequestException as exc:
                wait = 2 ** attempt
                logger.warning(f"[nation] requests error on attempt {attempt}: {exc}. Retry in {wait}s")
                time.sleep(wait)

        logger.error(f"[nation] All listing requests retries failed for {url}")
        return None

    def _parse_date(self, soup: BeautifulSoup) -> Optional[datetime]:
        time_tag = soup.find("time")
        if time_tag and time_tag.get("datetime"):
            try:
                return datetime.fromisoformat(time_tag["datetime"].replace("Z", "+00:00"))
            except Exception:
                pass
        meta = soup.find("meta", property="article:published_time")
        if meta and meta.get("content"):
            try:
                return datetime.fromisoformat(meta["content"].replace("Z", "+00:00"))
            except Exception:
                pass
        return None

    # ------------------------------------------------------------------
    # Fallback: Playwright + stealth
    # ------------------------------------------------------------------

    def _get_article_urls_playwright(self) -> list[str]:
        """
        Playwright fallback for when Cloudflare blocks httpx.
        Requires: pip install playwright playwright-stealth
                  playwright install chromium
        """
        try:
            from playwright.sync_api import sync_playwright
            from playwright_stealth import stealth_sync
        except ImportError:
            logger.error(
                "[nation] playwright or playwright-stealth not installed. "
                "pip install playwright playwright-stealth && playwright install chromium"
            )
            return []

        urls = []
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=True,
                    args=[
                        "--no-sandbox",
                        "--disable-blink-features=AutomationControlled",
                        "--disable-dev-shm-usage",
                        "--disable-gpu",
                        "--window-size=1280,800",
                    ],
                )
                context = browser.new_context(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                    locale="en-US",
                    viewport={"width": 1280, "height": 800},
                    extra_http_headers={
                        "Accept-Language": "en-US,en;q=0.9",
                        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    },
                )
                page = context.new_page()
                stealth_sync(page)

                for listing_url in LISTING_URLS:
                    try:
                        page.goto(listing_url, wait_until="networkidle", timeout=35000)
                        time.sleep(random.uniform(3.0, 5.0))  # Wait for CF challenge
                        content = page.content()

                        if _is_cloudflare_challenge(content):
                            logger.warning(f"[nation] Playwright still challenged on {listing_url}")
                            continue

                        soup = BeautifulSoup(content, "html.parser")
                        page_urls = self._parse_listing(soup)
                        urls.extend(page_urls)
                        logger.info(f"[nation][playwright] Found {len(page_urls)} URLs on {listing_url}")

                    except Exception as e:
                        logger.error(f"[nation][playwright] Error on {listing_url}: {e}")

                browser.close()

        except Exception as e:
            logger.error(f"[nation][playwright] Launch error: {e}")

        return list(dict.fromkeys(urls))
