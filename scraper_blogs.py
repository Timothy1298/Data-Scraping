"""
scraper_blogs.py
---------------
SITE: The Elephant, Africa Uncensored, Robert Alai, Nyakundi
TECH: Requests + BeautifulSoup (static HTML) with site-specific fallbacks
SCHEDULE: Every 2-6 hours for blogs, depending on feed freshness

This module contains four blog-focused scrapers. Most are static WordPress/
Blogger sites, so BeautifulSoup is sufficient. Nyakundi is currently parked on
a landing page and is included here as a best-effort stub; if the blog returns
proper content later, this scraper will pick it up automatically.
"""

import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Optional

from bs4 import BeautifulSoup

try:
    from .base_scraper import BaseScraper
except ImportError:
    from base_scraper import BaseScraper

logger = logging.getLogger(__name__)

POLITICAL_KEYWORDS = [
    "ruto", "raila", "odinga", "uhuru", "kenyatta", "gachagua", "mudavadi",
    "wetangula", "karua", "parliament", "senate", "government", "county",
    "governor", "mp ", "mps ", "cabinet", "minister", "hustler", "azimio",
    "kenya kwanza", "jubilee", "odm", "election", "ballot", "vote", "tax",
    "finance bill", "budget", "protest", "maandamano", "police", "corruption",
    "iebc", "senator", "political", "rally", "coalition", "nomination",
    "ward", "party", "security", "governance", "policy",
]


def _parse_iso_datetime(value: str) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return None


def _ensure_utc_naive(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _extract_json_ld_date(soup: BeautifulSoup) -> Optional[datetime]:
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except Exception:
            continue

        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            date_str = item.get("datePublished") or item.get("dateModified")
            if date_str:
                parsed = _parse_iso_datetime(date_str)
                if parsed:
                    return parsed
    return None


def _is_js_cookie_gate(html: str) -> bool:
    lowered = html.lower()
    return "tztc=" in lowered and "/aes.js" in lowered


class ElephantScraper(BaseScraper):
    """Scraper for The Elephant (theelephant.info)."""

    source_name = "the_elephant"
    source_type = "news_site"
    base_url = "https://www.theelephant.info"
    RATE_LIMIT_RANGE = (4.0, 8.0)
    LISTING_URLS = [
        f"{base_url}/",
        f"{base_url}/analysis/",
        f"{base_url}/opinion/",
        f"{base_url}/reflections/",
        f"{base_url}/videos/",
    ]
    MAX_ARTICLES_PER_RUN = 5

    def scrape(self) -> list[dict]:
        posts = []
        article_urls = self._get_article_urls()
        logger.info(f"[{self.source_name}] Found {len(article_urls)} article URLs")

        for url in article_urls[: self.MAX_ARTICLES_PER_RUN]:
            post = self._scrape_article(url)
            if post:
                posts.append(post)
        return posts

    def _get_article_urls(self) -> list[str]:
        urls = []
        for listing_url in self.LISTING_URLS:
            soup = self._fetch_soup(listing_url)
            if not soup:
                continue
            candidates = soup.select(".entry-title a[href], h2.entry-title a[href], article a[href]")
            for link in candidates:
                href = link.get("href", "").strip()
                title_text = link.get_text(strip=True).lower()
                if not href or len(title_text) < 10:
                    continue
                if not href.startswith("http"):
                    href = self.base_url.rstrip("/") + "/" + href.lstrip("/")
                if self.base_url not in href:
                    continue
                if not any(kw in title_text for kw in POLITICAL_KEYWORDS):
                    continue
                if href not in urls:
                    urls.append(href)
        return urls

    def _scrape_article(self, url: str) -> Optional[dict]:
        soup = self._fetch_soup(url)
        if not soup:
            return None
        title = ""
        for sel in ["h1.entry-title", "article .entry-title", "h1", ".post-title"]:
            tag = soup.select_one(sel)
            if tag:
                title = tag.get_text(strip=True)
                break

        body = ""
        for sel in ["article .entry-content", "article .post-body", "article .post-content", "div.entry-content"]:
            content_div = soup.select_one(sel)
            if content_div:
                for noise in content_div.find_all(["script", "style", "aside", "figure", "nav"]):
                    noise.decompose()
                paragraphs = content_div.find_all("p")
                body = " ".join(p.get_text(strip=True) for p in paragraphs if len(p.get_text(strip=True)) > 30)
                if body:
                    break

        if not body:
            meta = soup.find("meta", {"name": "description"}) or soup.find("meta", property="og:description")
            if meta and meta.get("content"):
                body = meta["content"].strip()

        if not body or len(body) < 50:
            return None

        published_at = self._parse_date(soup)
        full_text = f"{title}. {body}".strip()
        return {
            "text": full_text[:5000],
            "url": url,
            "published_at": published_at,
            "language": "en",
        }

    def _parse_date(self, soup: BeautifulSoup) -> Optional[datetime]:
        if (parsed := _extract_json_ld_date(soup)):
            return parsed

        time_tag = soup.find("time")
        if time_tag and time_tag.get("datetime"):
            return _parse_iso_datetime(time_tag["datetime"])

        meta = soup.find("meta", property="article:published_time")
        if meta and meta.get("content"):
            return _parse_iso_datetime(meta["content"])

        return None

    def _fetch_soup(self, url: str) -> Optional[BeautifulSoup]:
        resp = self.fetch(url)
        html = resp.text if resp else None

        if html and not _is_js_cookie_gate(html):
            return BeautifulSoup(html, "html.parser")

        logger.info(f"[{self.source_name}] Static fetch hit JS gate for {url}; trying Playwright")
        html = self.fetch_dynamic_html(url, extra_wait=4.0)
        if html:
            return BeautifulSoup(html, "html.parser")
        return None


class AfricaUncensoredScraper(BaseScraper):
    """Scraper for Africa Uncensored (africauncensored.online)."""

    source_name = "africa_uncensored"
    source_type = "news_site"
    base_url = "https://africauncensored.online"
    RATE_LIMIT_RANGE = (4.0, 8.0)
    LISTING_URLS = [f"{base_url}/"]
    MAX_ARTICLES_PER_RUN = 5

    def scrape(self) -> list[dict]:
        posts = []
        article_urls = self._get_article_urls()
        logger.info(f"[{self.source_name}] Found {len(article_urls)} article URLs")

        for url in article_urls[: self.MAX_ARTICLES_PER_RUN]:
            post = self._scrape_article(url)
            if post:
                posts.append(post)
        return posts

    def _get_article_urls(self) -> list[str]:
        urls = []
        for listing_url in self.LISTING_URLS:
            resp = self.fetch(listing_url)
            if not resp:
                continue
            soup = BeautifulSoup(resp.text, "html.parser")
            for link in soup.select("article.post a[href], a[href*='/blog/']"):
                href = link.get("href", "").strip()
                title_text = link.get_text(strip=True).lower()
                if not href or len(title_text) < 10:
                    continue
                if not href.startswith("http"):
                    href = self.base_url.rstrip("/") + "/" + href.lstrip("/")
                if self.base_url not in href:
                    continue
                if not any(kw in title_text for kw in POLITICAL_KEYWORDS):
                    continue
                if href not in urls:
                    urls.append(href)
        return urls

    def _scrape_article(self, url: str) -> Optional[dict]:
        resp = self.fetch(url)
        if not resp:
            return None

        soup = BeautifulSoup(resp.text, "html.parser")
        title = ""
        for sel in ["h1", "article h1", ".post-title", ".entry-title"]:
            tag = soup.select_one(sel)
            if tag:
                title = tag.get_text(strip=True)
                break

        body = ""
        for sel in ["article.post", "article.post-6714", "article.post", ".vlog-site-content article"]:
            content_block = soup.select_one(sel)
            if content_block:
                paragraphs = content_block.find_all("p")
                body = " ".join(p.get_text(strip=True) for p in paragraphs if len(p.get_text(strip=True)) > 30)
                if body:
                    break

        if not body:
            meta = soup.find("meta", {"name": "description"}) or soup.find("meta", property="og:description")
            if meta and meta.get("content"):
                body = meta["content"].strip()

        if not body or len(body) < 50:
            return None

        published_at = self._parse_date(soup)
        full_text = f"{title}. {body}".strip()
        return {
            "text": full_text[:5000],
            "url": url,
            "published_at": published_at,
            "language": "en",
        }

    def _parse_date(self, soup: BeautifulSoup) -> Optional[datetime]:
        if (parsed := _extract_json_ld_date(soup)):
            return parsed

        time_tag = soup.find("time")
        if time_tag and time_tag.get("datetime"):
            return _parse_iso_datetime(time_tag["datetime"])

        meta = soup.find("meta", property="article:published_time")
        if meta and meta.get("content"):
            return _parse_iso_datetime(meta["content"])

        return None


class RobertAlaiScraper(BaseScraper):
    """Scraper for Robert Alai's Blogger site."""

    source_name = "robert_alai"
    source_type = "blog"
    base_url = "https://robertalai.blogspot.com"
    FEED_URL = f"{base_url}/feeds/posts/default?alt=json&max-results=50"
    RATE_LIMIT_RANGE = (4.0, 8.0)
    LISTING_URLS = [f"{base_url}/"]
    MAX_ARTICLES_PER_RUN = 5
    MAX_ARTICLE_AGE_DAYS = 365

    def scrape(self) -> list[dict]:
        posts = []
        article_urls = self._get_article_urls()
        logger.info(f"[{self.source_name}] Found {len(article_urls)} article URLs")

        for url in article_urls[: self.MAX_ARTICLES_PER_RUN]:
            post = self._scrape_article(url)
            if post:
                posts.append(post)
        return posts

    def _get_article_urls(self) -> list[str]:
        urls = []
        feed_urls = self._get_article_urls_from_feed()
        if feed_urls:
            urls.extend(feed_urls)

        for listing_url in self.LISTING_URLS:
            resp = self.fetch(listing_url)
            if not resp:
                continue
            soup = BeautifulSoup(resp.text, "html.parser")
            for link in soup.select(
                "h3.post-title.entry-title a[href], .post-title a[href], .entry-title a[href], "
                "a[href*='blogspot.com/20'], a[href$='.html']"
            ):
                href = link.get("href", "").strip()
                title_text = link.get_text(strip=True).lower()
                if not href or len(title_text) < 5:
                    continue
                if not href.startswith("http"):
                    href = self.base_url.rstrip("/") + "/" + href.lstrip("/")
                href = href.split("#", 1)[0]
                if href not in urls and self.base_url in href:
                    urls.append(href)
        return urls

    def _get_article_urls_from_feed(self) -> list[str]:
        urls = []
        resp = self.fetch(self.FEED_URL)
        if not resp:
            return urls

        try:
            payload = resp.json()
        except Exception:
            return urls

        entries = payload.get("feed", {}).get("entry", [])
        cutoff = datetime.utcnow() - timedelta(days=self.MAX_ARTICLE_AGE_DAYS)
        recent_entries = 0

        for entry in entries:
            published_at = _ensure_utc_naive(_parse_iso_datetime(entry.get("published", {}).get("$t", "")))
            if published_at and published_at < cutoff:
                continue
            recent_entries += 1

            for link in entry.get("link", []):
                if link.get("rel") == "alternate":
                    href = (link.get("href") or "").split("#", 1)[0]
                    if href and href not in urls and self.base_url in href:
                        urls.append(href)
                    break

        if urls:
            logger.info(f"[{self.source_name}] Feed returned {len(urls)} recent article URLs")
        else:
            logger.info(
                f"[{self.source_name}] Feed returned 0 recent article URLs "
                f"from {len(entries)} entries checked"
            )
        return urls

    def _scrape_article(self, url: str) -> Optional[dict]:
        resp = self.fetch(url)
        if not resp:
            return None

        soup = BeautifulSoup(resp.text, "html.parser")
        title = ""
        for sel in ["h3.post-title.entry-title", "h3.entry-title", "h1", ".post-title"]:
            tag = soup.select_one(sel)
            if tag:
                title = tag.get_text(strip=True)
                break

        body = ""
        for sel in ["div.post-body", "div.entry-content", ".post"]:
            content_div = soup.select_one(sel)
            if content_div:
                paragraphs = content_div.find_all("p")
                body = " ".join(p.get_text(strip=True) for p in paragraphs if len(p.get_text(strip=True)) > 30)
                if body:
                    break

        if not body:
            meta = soup.find("meta", {"name": "description"}) or soup.find("meta", property="og:description")
            if meta and meta.get("content"):
                body = meta["content"].strip()

        if not body or len(body) < 50:
            return None

        published_at = _ensure_utc_naive(self._parse_date(soup))
        if published_at and published_at < datetime.utcnow() - timedelta(days=self.MAX_ARTICLE_AGE_DAYS):
            logger.info(f"[{self.source_name}] Skipping old article: {url}")
            return None
        full_text = f"{title}. {body}".strip()
        if not any(kw in full_text.lower() for kw in POLITICAL_KEYWORDS):
            logger.info(f"[{self.source_name}] Skipping non-political article: {url}")
            return None
        return {
            "text": full_text[:5000],
            "url": url,
            "published_at": published_at,
            "language": "en",
        }

    def _parse_date(self, soup: BeautifulSoup) -> Optional[datetime]:
        abbr = soup.find("abbr", class_="published")
        if abbr and abbr.get("title"):
            parsed = _parse_iso_datetime(abbr["title"])
            if parsed:
                return parsed

        if (parsed := _extract_json_ld_date(soup)):
            return parsed

        time_tag = soup.find("time")
        if time_tag and time_tag.get("datetime"):
            return _parse_iso_datetime(time_tag["datetime"])

        return None


class NyakundiScraper(BaseScraper):
    """Scraper for Nyakundi (nyakundi.net) — currently parked behind a landing page."""

    source_name = "nyakundi"
    source_type = "blog"
    base_url = "https://nyakundi.net"
    RATE_LIMIT_RANGE = (6.0, 10.0)
    LISTING_URLS = [f"{base_url}/"]
    MAX_ARTICLES_PER_RUN = 12

    LANDER_INDICATORS = [
        "LANDER_SYSTEM",
        "parking",
        "parking-lander",
        "window.onload=function(){window.location.href=\"/lander\"}",
    ]

    def scrape(self) -> list[dict]:
        posts = []
        article_urls = self._get_article_urls()
        if not article_urls:
            logger.warning(f"[{self.source_name}] No article URLs found; site may be parked or unavailable")
            return []

        logger.info(f"[{self.source_name}] Found {len(article_urls)} article URLs")
        for url in article_urls[: self.MAX_ARTICLES_PER_RUN]:
            post = self._scrape_article(url)
            if post:
                posts.append(post)
        return posts

    def _is_parking_page(self, text: str) -> bool:
        lowered = text.lower()
        return any(indicator.lower() in lowered for indicator in self.LANDER_INDICATORS)

    def _get_article_urls(self) -> list[str]:
        urls = []
        for listing_url in self.LISTING_URLS:
            resp = self.fetch(listing_url)
            if not resp:
                continue
            if self._is_parking_page(resp.text):
                logger.warning(f"[{self.source_name}] Detected parking/landing page on {listing_url}")
                continue

            soup = BeautifulSoup(resp.text, "html.parser")
            for link in soup.find_all("a", href=True):
                href = link["href"].strip()
                title_text = link.get_text(strip=True).lower()
                if not href or len(title_text) < 10:
                    continue
                if not href.startswith("http"):
                    href = self.base_url.rstrip("/") + "/" + href.lstrip("/")
                if self.base_url not in href:
                    continue
                if "/202" not in href and "/blog/" not in href:
                    continue
                if not any(kw in title_text for kw in POLITICAL_KEYWORDS):
                    continue
                if href not in urls:
                    urls.append(href)
        return urls

    def _scrape_article(self, url: str) -> Optional[dict]:
        resp = self.fetch(url)
        if not resp:
            return None

        soup = BeautifulSoup(resp.text, "html.parser")
        title = ""
        for sel in ["h1", "h2", "h3.post-title.entry-title", ".post-title"]:
            tag = soup.select_one(sel)
            if tag:
                title = tag.get_text(strip=True)
                break

        body = ""
        for sel in ["article", "div.post-body", "div.entry-content", "div.post"]:
            content_div = soup.select_one(sel)
            if content_div:
                paragraphs = content_div.find_all("p")
                body = " ".join(p.get_text(strip=True) for p in paragraphs if len(p.get_text(strip=True)) > 30)
                if body:
                    break

        if not body:
            meta = soup.find("meta", {"name": "description"}) or soup.find("meta", property="og:description")
            if meta and meta.get("content"):
                body = meta["content"].strip()

        if not body or len(body) < 50:
            return None

        published_at = self._parse_date(soup)
        full_text = f"{title}. {body}".strip()
        return {
            "text": full_text[:5000],
            "url": url,
            "published_at": published_at,
            "language": "en",
        }

    def _parse_date(self, soup: BeautifulSoup) -> Optional[datetime]:
        if (parsed := _extract_json_ld_date(soup)):
            return parsed
        time_tag = soup.find("time")
        if time_tag and time_tag.get("datetime"):
            return _parse_iso_datetime(time_tag["datetime"])
        meta = soup.find("meta", property="article:published_time")
        if meta and meta.get("content"):
            return _parse_iso_datetime(meta["content"])
        abbr = soup.find("abbr", class_="published")
        if abbr and abbr.get("title"):
            return _parse_iso_datetime(abbr["title"])
        return None
