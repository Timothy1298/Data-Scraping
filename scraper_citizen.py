"""
scraper_citizen.py
------------------
SITE: Citizen Digital (citizen.digital)
TECH: SSR-first requests scraper with Playwright fallback
SCHEDULE: Every 60 minutes (Tier 2 in blueprint)

Live checks on April 28, 2026 showed:
  - Old citizentv.co.ke/news/* routes 301 to the generic citizen.digital homepage.
  - citizen.digital serves large server-rendered Nuxt HTML, not an empty SPA shell.
  - Article pages expose clean NewsArticle JSON-LD and readable paragraphs in main.content.

Durable strategy:
  1. Fetch citizen.digital listing surfaces with normal HTTP first.
  2. Extract /article/* links from SSR HTML.
  3. Fetch each article over HTTP and parse JSON-LD + main.content paragraphs.
  4. Only use Playwright if the static HTML is empty/thin or we hit a challenge page.
"""

import json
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
    "kenya kwanza", "jubilee", "odm", "election", "vote", "tax",
    "finance bill", "budget", "protest", "maandamano", "police", "corruption",
    "iebc", "senator", "political", "rally", "coalition",
]

LISTING_URLS = [
    "https://citizen.digital/?source=politics",
    "https://citizen.digital/?source=kenya",
]

MAX_ARTICLES_PER_RUN = 5

ARTICLE_STOP_MARKERS = [
    "Citizen Digital wants to hear from you.",
    "Share your perspective with the Citizen Digital community.",
    "Moderation applies",
    "This discussion is waiting for your voice.",
    "Join the Discussion",
    "trending now",
    "latest stories",
    "Tags",
]


def _is_cloudflare_challenge(html: str) -> bool:
    indicators = [
        "Just a moment", "_cf_chl_opt", "cf-browser-verification",
        "challenge-running", "Checking your browser",
    ]
    return any(ind in html for ind in indicators)


def _extract_json_ld_date(soup: BeautifulSoup) -> Optional[datetime]:
    """Extract datePublished from JSON-LD structured data."""
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
            # Handle both single object and list
            items = data if isinstance(data, list) else [data]
            for item in items:
                date_str = item.get("datePublished") or item.get("dateModified")
                if date_str:
                    return datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        except Exception:
            continue
    return None


class CitizenScraper(BaseScraper):
    """
    Scraper for citizen.digital.
    Uses server-rendered HTML first and falls back to Playwright only when needed.
    """

    source_name = "citizen"
    source_type = "news_site"
    base_url = "https://citizen.digital"

    RATE_LIMIT_RANGE = (4.0, 8.0)

    def scrape(self) -> list[dict]:
        posts = []
        article_urls = self._collect_article_urls()
        logger.info(f"[citizen] Found {len(article_urls)} candidate article URLs")

        for url in article_urls[:MAX_ARTICLES_PER_RUN]:
            post = self._scrape_article(url)
            if post:
                posts.append(post)

        return posts

    def _collect_article_urls(self) -> list[str]:
        """Fetch listing surfaces and collect article URLs."""
        urls = []

        for listing_url in LISTING_URLS:
            try:
                html = self._fetch_listing_html(listing_url)
                if not html:
                    continue

                soup = BeautifulSoup(html, "html.parser")
                page_urls = self._parse_listing_urls(soup)
                logger.info(f"[citizen] Parsed {len(page_urls)} URLs from {listing_url}")
                urls.extend(page_urls)

            except Exception as e:
                logger.error(f"[citizen] Error on listing {listing_url}: {e}")

        return list(dict.fromkeys(urls))

    def _fetch_listing_html(self, url: str) -> Optional[str]:
        html = self._fetch_static_html(url)

        if html and not _is_cloudflare_challenge(html):
            return html

        logger.info(f"[citizen] Static listing fetch was thin for {url}; trying dynamic fallback")
        html = self.fetch_dynamic_html(url)
        if html and not _is_cloudflare_challenge(html):
            return html
        return None

    def _parse_listing_urls(self, soup: BeautifulSoup) -> list[str]:
        """Parse article links from SSR HTML."""
        urls = []

        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if not href.startswith("/article/"):
                continue
            text = " ".join(a.get_text(" ", strip=True).split())
            if len(text) < 15:
                continue
            href = self.base_url.rstrip("/") + href
            if href not in urls:
                urls.append(href)

        return urls

    def _scrape_article(self, url: str) -> Optional[dict]:
        """Fetch and scrape a single Citizen article."""
        try:
            html = self._fetch_article_html(url)
            if not html:
                return None

            soup = BeautifulSoup(html, "html.parser")

            title = ""
            for sel in [
                "h1.js-article-title",
                "h1[class*='article-header__title']",
                "h1[itemprop='headline']",
                "h1",
            ]:
                tag = soup.select_one(sel)
                if tag:
                    title = " ".join(tag.get_text(" ", strip=True).split())
                    break

            body = self._extract_article_body(soup)

            if not body or len(body) < 50:
                logger.info(f"[citizen] Skipping {url}: no usable body extracted")
                return None

            published_at = _extract_json_ld_date(soup)
            if not published_at:
                time_tag = soup.find("time")
                if time_tag and time_tag.get("datetime"):
                    try:
                        published_at = datetime.fromisoformat(time_tag["datetime"].replace("Z", "+00:00"))
                    except Exception:
                        pass

            full_text = f"{title}. {body}".strip()
            if not any(kw in full_text.lower() for kw in POLITICAL_KEYWORDS):
                logger.info(f"[citizen] Skipping {url}: extracted text not political enough")
                return None

            return {
                "text": full_text[:5000],
                "url": url,
                "published_at": published_at,
                "language": "en",
            }

        except Exception as e:
            logger.error(f"[citizen] Error scraping article {url}: {e}")
            return None

    def _fetch_article_html(self, url: str) -> Optional[str]:
        html = self._fetch_static_html(url)

        if html and not _is_cloudflare_challenge(html):
            return html

        logger.info(f"[citizen] Static article fetch was thin for {url}; trying dynamic fallback")
        html = self.fetch_dynamic_html(url)
        if html and not _is_cloudflare_challenge(html):
            return html
        return None

    def _fetch_static_html(self, url: str) -> Optional[str]:
        """
        Citizen currently serves richer SSR HTML to requests than to httpx.
        Use requests for the primary fetch path and keep Playwright as fallback.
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
                    f"[citizen/requests] GET {url} -> {response.status_code} "
                    f"(final: {response.url}, len: {len(response.text)})"
                )
                if response.status_code == 200:
                    return response.text
                if response.status_code in (401, 403):
                    logger.warning(f"[citizen] {response.status_code} on {url} — may be blocked")
                    return None
                if response.status_code == 429:
                    wait = 60 * attempt
                    logger.warning(f"[citizen] 429 rate-limited. Waiting {wait}s")
                    time.sleep(wait)
                    continue
                if response.status_code in (502, 503, 504):
                    wait = (2 ** attempt)
                    logger.warning(f"[citizen] {response.status_code} on {url}. Retry in {wait}s")
                    time.sleep(wait)
                    continue
                logger.warning(f"[citizen] HTTP {response.status_code} on {url}")
                return None
            except requests.RequestException as exc:
                wait = (2 ** attempt)
                logger.warning(f"[citizen] requests error on attempt {attempt}: {exc}. Retry in {wait}s")
                time.sleep(wait)

        logger.error(f"[citizen] All static requests retries failed for {url}")
        return None

    def _extract_article_body(self, soup: BeautifulSoup) -> str:
        main = soup.select_one("main.content") or soup.select_one("main")
        if main:
            paragraphs = []
            for p in main.find_all("p"):
                text = " ".join(p.get_text(" ", strip=True).split())
                if not text:
                    continue
                if any(marker.lower() in text.lower() for marker in ARTICLE_STOP_MARKERS):
                    break
                if len(text) >= 40:
                    paragraphs.append(text)
            if paragraphs:
                return " ".join(paragraphs)

        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string or "")
            except Exception:
                continue
            items = data if isinstance(data, list) else [data]
            for item in items:
                if not isinstance(item, dict):
                    continue
                if item.get("@type") == "NewsArticle":
                    description = " ".join(str(item.get("description", "")).split())
                    if len(description) >= 40:
                        return description

        return ""
