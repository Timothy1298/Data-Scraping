"""
scraper_tuko.py
---------------
SITE: Tuko.co.ke
TECH: Requests + BeautifulSoup (static HTML — but READ WARNING BELOW)
SCHEDULE: Every 30 minutes (Tier 1 in blueprint)

=== HOW THE SITE WORKS (as of 2025) ===
Tuko.co.ke is one of Kenya's highest-traffic news sites (Aller Media group).
It is served via Cloudflare CDN. This is the critical difference from Kenyans.co.ke.

>>> WHAT CLOUDFLARE DOES HERE <<<
Tuko uses Cloudflare in "medium" protection mode:
  - Bot Fight Mode is ENABLED (detects automation via TLS fingerprinting, JA3/JA4 hashes)
  - JS Challenge: Cloudflare occasionally issues a JS-based challenge (the "checking your
    browser" interstitial) for IPs it hasn't seen before, or datacentre IPs.
  - On a new VPS/server IP, the FIRST few requests may get a 403 or the JS challenge page.
  - After the server IP is "trusted" (i.e., served content at least once with no abuse),
    subsequent requests with a correct UA usually go through fine.

>>> PRACTICAL BEHAVIOUR FROM A VPS (Render/Railway/Hetzner) <<<
  - Residential IPs: 95%+ success with correct UA + headers. Tuko does NOT aggressively
    block non-datacenter IPs.
  - VPS/cloud IPs (Render, Railway, DigitalOcean): ~70–80% success with correct UA.
    The JS challenge is the main obstacle. Requests+BeautifulSoup CANNOT solve JS challenges.
  - Playwright (headless Chromium): Solves the JS challenge by running real JS.
    However, Cloudflare's Bot Fight Mode uses TLS/JA3 fingerprinting and may detect
    Playwright's headless mode via the "HeadlessChrome" string in the UA or missing
    browser APIs (navigator.webdriver = true).

>>> RECOMMENDED APPROACH FOR TUKO <<<
1. Try requests + BeautifulSoup FIRST (this module). Works most of the time.
2. If you get a Cloudflare challenge page (HTML contains "Just a moment"), fall back
   to Playwright automatically (see scraper_tuko_playwright.py).
3. If even Playwright is blocked, use cloudscraper library as last resort.
   cloudscraper handles CF's challenge by emulating browser JS execution.

Tuko article HTML structure:
  - Listing: <article> or <div class="c-article-card"> with <a> links
  - Full article: <div class="c-article-body"> or <div itemprop="articleBody">
  - Date: <time datetime="..."> or <meta property="article:published_time">
"""

import logging
from datetime import datetime
from typing import Optional

from urllib.parse import urlparse

from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag

from .base_scraper import BaseScraper

logger = logging.getLogger(__name__)

TUKO_STOP_MARKERS = (
    "Source: TUKO.co.ke",
    "Authors:",
    "Tags:",
    "Latest",
    "Trending",
    "Top stories",
    "More about our company",
)

POLITICAL_KEYWORDS = [
    "ruto", "raila", "odinga", "uhuru", "gachagua", "mudavadi", "wetangula",
    "karua", "parliament", "senate", "government", "county", "governor",
    "mp ", "cabinet", "minister", "hustler", "azimio", "kenya kwanza",
    "jubilee", "odm", "election", "vote", "tax", "finance bill", "budget",
    "protest", "maandamano", "police", "corruption", "iebc", "senator",
    "ward", "political", "rally", "party", "coalition", "nomination",
]

PAGES_TO_SCRAPE = 2
MAX_ARTICLES_PER_RUN = 5


class TukoScraper(BaseScraper):
    """
    Scraper for Tuko.co.ke.
    Attempts requests+BS4 first. Detects Cloudflare challenge page and
    raises CloudflareDetected so the orchestrator can switch to Playwright.
    """

    source_name = "tuko"
    source_type = "news_site"
    base_url = "https://www.tuko.co.ke"

    # Tuko has Cloudflare — be extra polite: 5–8s between requests
    RATE_LIMIT_RANGE = (5.0, 8.0)

    def scrape(self) -> list[dict]:
        posts = []
        article_urls = self._get_article_urls()
        logger.info(f"[tuko] Found {len(article_urls)} candidate URLs")

        for url in article_urls:
            post = self._scrape_article(url)
            if post:
                posts.append(post)

        return posts

    def _is_cloudflare_challenge(self, html: str) -> bool:
        """Detect if Cloudflare returned a challenge page instead of content."""
        indicators = [
            "Just a moment",
            "cf-browser-verification",
            "challenge-running",
            "Checking your browser",
            "_cf_chl_opt",
            "cloudflare-static/rocket-loader",
        ]
        return any(ind in html for ind in indicators)

    def _get_article_urls(self) -> list[str]:
        """Scrape Tuko's politics/news listing pages for article links."""
        urls = []
        listing_pages = [
            (f"{self.base_url}/politics/", False),
            (f"{self.base_url}/kenya/", True),
        ]

        for listing_url, require_keywords in listing_pages:
            resp = self.fetch(listing_url)
            soups = []
            if resp:
                html = resp.text
                if self._is_cloudflare_challenge(html):
                    logger.warning(f"[tuko] Cloudflare challenge detected on {listing_url}; trying dynamic fallback")
                else:
                    static_soup = BeautifulSoup(html, "html.parser")
                    soups.append(static_soup)
                    logger.debug(f"[tuko] Static listing fetched: {listing_url} len={len(html)}")

            urls_before = len(urls)
            used_dynamic = False

            if not soups:
                dynamic_soup = self.fetch_dynamic_soup(listing_url)
                if dynamic_soup:
                    soups.append(dynamic_soup)
                    used_dynamic = True

            for soup in soups:
                link_tags = []
                link_tags += soup.select("a.c-article-card__link")
                link_tags += [tag.find("a") for tag in soup.select("article h2, article h3") if tag.find("a")]
                for a_tag in soup.find_all("a", href=True):
                    href = a_tag["href"]
                    path = urlparse(href).path if href.startswith("http") else href
                    if path.startswith("/politics/") or path.startswith("/kenya/"):
                        if a_tag not in link_tags:
                            link_tags.append(a_tag)

                for href in self.extract_json_ld_links(
                    soup,
                    allowed_domain="tuko.co.ke",
                    allowed_paths=("/politics/", "/kenya/"),
                ):
                    urls.append(href)

                logger.debug(
                    f"[tuko] listing={listing_url} raw_links={len(link_tags)} jsonld_links={len(urls)}"
                )

                for link in link_tags:
                    if not link or not link.get("href"):
                        continue
                    title_text = link.get_text(strip=True).lower()
                    if len(title_text) < 10:
                        continue

                    href = link["href"]
                    if not href.startswith("http"):
                        href = self.base_url + href
                    path = urlparse(href).path
                    if path.rstrip("/") in ("/politics", "/kenya", "/kenya/counties"):
                        continue
                    if href not in urls and self.base_url in href:
                        urls.append(href)

            if len(urls) == urls_before and not used_dynamic:
                dynamic_soup = self.fetch_dynamic_soup(listing_url)
                if dynamic_soup:
                    logger.info(f"[tuko] Static parse yielded 0 URLs for {listing_url}; trying dynamic DOM")
                    link_tags = []
                    link_tags += dynamic_soup.select("a.c-article-card__link")
                    link_tags += [tag.find("a") for tag in dynamic_soup.select("article h2, article h3") if tag.find("a")]
                    for a_tag in dynamic_soup.find_all("a", href=True):
                        href = a_tag["href"]
                        path = urlparse(href).path if href.startswith("http") else href
                        if path.startswith("/politics/") or path.startswith("/kenya/"):
                            if a_tag not in link_tags:
                                link_tags.append(a_tag)
                    for href in self.extract_json_ld_links(
                        dynamic_soup,
                        allowed_domain="tuko.co.ke",
                        allowed_paths=("/politics/", "/kenya/"),
                    ):
                        if href not in urls:
                            urls.append(href)
                    for link in link_tags:
                        if not link or not link.get("href"):
                            continue
                        href = link["href"]
                        if not href.startswith("http"):
                            href = self.base_url + href
                        path = urlparse(href).path
                        if path.rstrip("/") in ("/politics", "/kenya", "/kenya/counties"):
                            continue
                        if href not in urls and self.base_url in href:
                            urls.append(href)

        return urls[:MAX_ARTICLES_PER_RUN]

    def _scrape_article(self, url: str) -> Optional[dict]:
        """Fetch and parse a single Tuko article."""
        resp = self.fetch(url)
        if not resp:
            return None

        html = resp.text

        if self._is_cloudflare_challenge(html):
            logger.warning(f"[tuko] CF challenge on article page: {url}")
            return None

        soup = BeautifulSoup(html, "html.parser")

        # Title
        title = ""
        for sel in ["h1.c-article__title", "h1[itemprop='headline']", "h1"]:
            tag = soup.select_one(sel)
            if tag:
                title = tag.get_text(strip=True)
                break

        # Body — Tuko uses itemprop="articleBody" or .c-article-body
        body = ""
        for sel in [
            "[itemprop='articleBody']",
            ".c-article-body",
            ".article-body",
            ".entry-content",
        ]:
            content_div = soup.select_one(sel)
            if content_div:
                for noise in content_div.find_all(["script", "style", "aside", "figure", "figcaption"]):
                    noise.decompose()
                paragraphs = content_div.find_all("p")
                body = " ".join(
                    p.get_text(strip=True) for p in paragraphs
                    if len(p.get_text(strip=True)) > 30
                )
                if body:
                    break

        if not body:
            dynamic_soup = self.fetch_dynamic_soup(url)
            if dynamic_soup:
                for sel in [
                    "[itemprop='articleBody']",
                    ".c-article-body",
                    ".article-body",
                    ".entry-content",
                    "main",
                ]:
                    content_div = dynamic_soup.select_one(sel)
                    if content_div:
                        paragraphs = content_div.find_all("p")
                        body = " ".join(
                            p.get_text(strip=True) for p in paragraphs
                            if len(p.get_text(strip=True)) > 30
                        )
                        if body:
                            break

        if not body:
            body = self._extract_text_after_headline(soup, title)

        if not body:
            dynamic_soup = self.fetch_dynamic_soup(url)
            if dynamic_soup:
                body = self._extract_text_after_headline(dynamic_soup, title)

        if not body:
            logger.debug(f"[tuko] No body extracted for article: {url}")
            return None

        published_at = self._parse_date(soup)
        full_text = f"{title}. {body}".strip()
        if len(full_text) < 50:
            logger.debug(f"[tuko] Article text too short after parse: {url}")
            return None
        if not any(kw in full_text.lower() for kw in POLITICAL_KEYWORDS):
            logger.debug(f"[tuko] Parsed article not political enough: {url}")
            return None

        return {
            "text": full_text[:5000],
            "url": url,
            "published_at": published_at,
            "language": "en",
        }

    def _extract_text_after_headline(self, soup: BeautifulSoup, title: str) -> str:
        title_tag = soup.find("h1")
        if not title_tag:
            return ""

        text_parts: list[str] = []

        for node in title_tag.next_elements:
            if isinstance(node, Tag):
                text = node.get_text(" ", strip=True)
            elif isinstance(node, NavigableString):
                text = str(node).strip()
            else:
                continue

            cleaned = " ".join(text.split())
            if not cleaned:
                continue
            if cleaned == title or cleaned.lower() == title.lower():
                continue
            if any(marker.lower() in cleaned.lower() for marker in TUKO_STOP_MARKERS):
                break
            if cleaned.startswith("Published ") or cleaned.startswith("by ") or cleaned.endswith("min read"):
                continue
            if cleaned.startswith("CHECK OUT:") or cleaned.startswith("ATTENTION:") or cleaned.startswith("Read also "):
                continue
            if len(cleaned) < 25:
                continue

            if not text_parts or cleaned != text_parts[-1]:
                text_parts.append(cleaned)

            if len(text_parts) >= 12:
                break

        return " ".join(text_parts).strip()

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


# =============================================================================
# PLAYWRIGHT FALLBACK (for when Cloudflare blocks plain requests)
# =============================================================================
# If TukoScraper detects Cloudflare challenges consistently, swap to this class.
# Install: pip install playwright && playwright install chromium

class TukoPlaywrightScraper(BaseScraper):
    """
    Playwright-based Tuko scraper.
    Use when requests+BS4 is blocked by Cloudflare.

    IMPORTANT CLOUDFLARE + PLAYWRIGHT NOTES:
    - Use playwright-stealth (pip install playwright-stealth) to patch the
      headless navigator.webdriver flag. Without this, Cloudflare Bot Fight
      Mode WILL detect Playwright as a bot.
    - Use a REAL browser profile path if possible (--user-data-dir) to
      carry over cookies from previous sessions — reduces challenges.
    - Cloudflare's JS challenge typically resolves within 3-5 seconds.
      Always wait for the page to fully load (wait_for_selector or networkidle).
    - On a fresh server IP, expect 1-2 challenges per day. After the IP is
      "known" to Cloudflare, challenges become infrequent.
    """

    source_name = "tuko_playwright"
    source_type = "news_site"
    base_url = "https://www.tuko.co.ke"
    RATE_LIMIT_RANGE = (6.0, 10.0)

    def scrape(self) -> list[dict]:
        try:
            from playwright.sync_api import sync_playwright
            from playwright_stealth import stealth_sync  # pip install playwright-stealth
        except ImportError:
            logger.error(
                "[tuko_playwright] playwright or playwright-stealth not installed. "
                "Run: pip install playwright playwright-stealth && playwright install chromium"
            )
            return []

        posts = []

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
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                locale="en-US",
                viewport={"width": 1280, "height": 800},
            )
            page = context.new_page()
            stealth_sync(page)  # Patch webdriver flag

            article_urls = self._get_urls_playwright(page)
            for url in article_urls[:20]:
                post = self._scrape_article_playwright(page, url)
                if post:
                    posts.append(post)

            browser.close()

        return posts

    def _get_urls_playwright(self, page) -> list[str]:
        import time as t
        urls = []
        try:
            page.goto(f"{self.base_url}/politics/", wait_until="networkidle", timeout=30000)
            t.sleep(3)  # Wait for CF challenge to resolve if any
            content = page.content()
            soup = BeautifulSoup(content, "html.parser")
            for a in soup.find_all("a", href=True):
                href = a["href"]
                text = a.get_text(strip=True).lower()
                if any(kw in text for kw in ["ruto", "raila", "parliament", "government", "election"]):
                    if not href.startswith("http"):
                        href = self.base_url + href
                    if href not in urls and self.base_url in href:
                        urls.append(href)
        except Exception as e:
            logger.error(f"[tuko_playwright] Error getting URLs: {e}")
        return urls

    def _scrape_article_playwright(self, page, url: str) -> Optional[dict]:
        import time as t
        try:
            import random
            t.sleep(random.uniform(4.0, 8.0))
            page.goto(url, wait_until="networkidle", timeout=30000)
            t.sleep(2)
            content = page.content()
            soup = BeautifulSoup(content, "html.parser")

            title = soup.select_one("h1")
            title = title.get_text(strip=True) if title else ""

            body_div = soup.select_one("[itemprop='articleBody'], .c-article-body")
            if not body_div:
                return None
            for noise in body_div.find_all(["script", "style"]):
                noise.decompose()
            body = " ".join(p.get_text(strip=True) for p in body_div.find_all("p") if len(p.get_text(strip=True)) > 30)

            if not body:
                return None

            return {
                "text": f"{title}. {body}"[:5000],
                "url": url,
                "published_at": None,
                "language": "en",
            }
        except Exception as e:
            logger.error(f"[tuko_playwright] Error on {url}: {e}")
            return None
