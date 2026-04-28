"""
scraper_standard.py
-------------------
SITE: The Standard (standardmedia.co.ke)
TECH: Requests + BeautifulSoup (static HTML)
SCHEDULE: Every 60 minutes (Tier 2 in blueprint)

=== HOW THE SITE WORKS (as of 2025) ===
standardmedia.co.ke is a standard WordPress-based Kenyan news site.
It does NOT use Cloudflare Enterprise — it sits behind a basic CDN
(sometimes Cloudfront or basic Cloudflare Free tier).

>>> ANTI-BLOCKING STATUS: LOW RISK <<<
  - Standard Media is one of Kenya's oldest digital publishers but
    infrastructure is modest (they rely on African internet providers).
  - Plain requests with rotating UA + 4-7s delays works reliably.
  - No JS challenge, no Bot Fight Mode.
  - If blocked: it's usually a temporary IP-level soft-block.
    Switching UA and waiting 30 minutes usually resolves it.

>>> HTML STRUCTURE (standardmedia.co.ke, 2025) <<<
  Listing page: /politics/, /news/kenya/
    - Article containers: <article class="article-item"> or <div class="article-card">
    - Title link: <h3 class="article-title"> > <a> OR <h2> > <a>
    - Excerpt: <p class="article-excerpt"> or first <p> in the card

  Full article page:
    - Body: <div class="article-body"> or <div class="body-text"> or <div id="article-body">
    - Date: <time datetime="..."> OR <span class="date-published">

WHAT MIGHT BREAK:
  - WordPress theme update changing class names.
  - Moving to a JS-heavy frontend (unlikely for Standard Media's budget).
Fix: DevTools inspect on standardmedia.co.ke, update CSS selectors below.

DEPLOYMENT NOTE:
  - Works fine from Render/Railway. Standard has no datacenter IP discrimination.
  - If scraper starts returning 403 consistently, add a 15-minute back-off.
"""

import logging
from datetime import datetime
from typing import Optional

from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag

from .base_scraper import BaseScraper

logger = logging.getLogger(__name__)

PREMIUM_STOP_MARKERS = (
    "Premium Article",
    "Get Full Access",
    "Continue Reading",
    "Trending Now",
    "Popular this week",
    "Latest Stories",
)

POLITICAL_KEYWORDS = [
    "ruto", "raila", "odinga", "uhuru", "kenyatta", "gachagua", "mudavadi",
    "wetangula", "karua", "oparanya", "parliament", "senate", "government",
    "county", "governor", "mp ", "mps ", "cabinet", "minister", "hustler",
    "azimio", "kenya kwanza", "jubilee", "odm", "election", "ballot", "vote",
    "tax", "finance bill", "budget", "protest", "maandamano", "police",
    "corruption", "iebc", "senator", "speaker", "political", "rally",
    "coalition", "nomination", "ward", "cs ", "dp ", "president", "bbi",
]

LISTING_URLS = [
    "https://www.standardmedia.co.ke/category/3/politics",
    "https://www.standardmedia.co.ke/category/588/national",
    "https://www.standardmedia.co.ke/category/1/counties",
]

MAX_ARTICLES_PER_RUN = 5


class StandardScraper(BaseScraper):
    """
    Scraper for standardmedia.co.ke.
    Static HTML, low risk — requests + BeautifulSoup sufficient.
    """

    source_name = "standard"
    source_type = "news_site"
    base_url = "https://www.standardmedia.co.ke"

    # Standard is polite-friendly — 4-7s delays
    RATE_LIMIT_RANGE = (4.0, 7.0)

    def scrape(self) -> list[dict]:
        posts = []
        article_urls = self._get_article_urls()
        logger.info(f"[standard] Found {len(article_urls)} candidate article URLs")

        for url in article_urls[:MAX_ARTICLES_PER_RUN]:
            post = self._scrape_article(url)
            if post:
                posts.append(post)

        return posts

    def _get_article_urls(self) -> list[str]:
        """Collect article URLs from Standard listing pages."""
        urls = []
        blocked_prefixes = (
            "/category/",
            "/videos",
            "/podcast",
            "/cartoons",
            "/columnist",
            "/opinion",
            "/education",
            "/health",
            "/world",
            "/business",
            "/counties",
            "/fact-check",
        )
        blocked_urls = tuple(f"{self.base_url}{prefix}" for prefix in blocked_prefixes)

        for listing_url in LISTING_URLS:
            resp = self.fetch(listing_url)
            soups = []
            static_candidate_count = 0
            if resp:
                static_soup = BeautifulSoup(resp.text, "html.parser")
                soups.append(static_soup)
                static_candidate_count = len(static_soup.find_all("a", href=True))
            if not soups or static_candidate_count < 10:
                dynamic_soup = self.fetch_dynamic_soup(listing_url)
                if dynamic_soup:
                    soups.append(dynamic_soup)

            for soup in soups:
                link_candidates = []

                for article in soup.find_all("article"):
                    for heading in article.find_all(["h2", "h3", "h4"]):
                        a = heading.find("a")
                        if a:
                            link_candidates.append(a)

                for el in soup.select(".article-title, .story-title, .title-link"):
                    a = el.find("a") if el.name != "a" else el
                    if a:
                        link_candidates.append(a)

                for a in soup.find_all("a", href=True):
                    href = a["href"]
                    if any(path in href for path in ("/article/", "/politics/", "/national/", "/counties/")):
                        if len(a.get_text(strip=True)) > 10:
                            link_candidates.append(a)

                for href in self.extract_json_ld_links(
                    soup,
                    allowed_domain="standardmedia.co.ke",
                    allowed_paths=("/politics/", "/national/", "/counties/", "/article/"),
                ):
                    urls.append(href)

                for link in link_candidates:
                    href = link.get("href", "")
                    title_text = link.get_text(strip=True).lower()

                    if not href or len(title_text) < 5:
                        continue
                    if not href.startswith("http"):
                        href = self.base_url + href
                    if "standardmedia.co.ke" not in href:
                        continue
                    if href.startswith(blocked_urls):
                        continue
                    if href.rstrip("/") == listing_url.rstrip("/"):
                        continue
                    if href not in urls:
                        urls.append(href)

        return urls

    def _scrape_article(self, url: str) -> Optional[dict]:
        """Fetch and parse a single Standard article."""
        resp = self.fetch(url)
        if not resp:
            logger.debug(f"[standard] No response for article: {url}")
            return None

        soup = BeautifulSoup(resp.text, "html.parser")

        # Title
        title = ""
        for sel in [
            "h1.article-title",
            "h1.story-title",
            "h1[itemprop='headline']",
            "h1.title",
            "h1",
        ]:
            tag = soup.select_one(sel)
            if tag:
                title = tag.get_text(strip=True)
                break

        # Body
        body = ""
        for sel in [
            "div.article-body",
            "div.body-text",
            "div#article-body",
            "[itemprop='articleBody']",
            "div.story-body",
            "div.content-article",
            "main article",
            "article",
            "main",
            "section.article-body",
            "div[class*='article-body']",
            "div[class*='story-body']",
            "div[class*='content']",
        ]:
            content_div = soup.select_one(sel)
            if content_div:
                for noise in content_div.find_all(["script", "style", "aside", "figure", "nav", "form"]):
                    noise.decompose()
                for noise in content_div.select("[class*='share'], [class*='related'], [class*='promo'], [class*='newsletter']"):
                    noise.decompose()
                paragraphs = content_div.find_all("p")
                body = " ".join(
                    p.get_text(strip=True) for p in paragraphs
                    if len(p.get_text(strip=True)) > 20
                )
                if body:
                    break

        # Fallback: meta description
        if not body:
            meta = soup.find("meta", {"name": "description"}) or soup.find("meta", property="og:description")
            if meta and meta.get("content"):
                body = meta["content"]

        # Fallback for premium pages where the visible teaser sits as loose text
        # before the paywall prompt rather than inside a clean article-body block.
        if not body:
            body = self._extract_text_after_headline(soup, title)

        if not body:
            dynamic_soup = self.fetch_dynamic_soup(url)
            if dynamic_soup:
                for sel in [
                    "div.article-body",
                    "div.body-text",
                    "div#article-body",
                    "[itemprop='articleBody']",
                    "div.story-body",
                    "div.content-article",
                    "main article",
                    "article",
                    "main",
                    "section.article-body",
                    "div[class*='article-body']",
                    "div[class*='story-body']",
                    "div[class*='content']",
                ]:
                    content_div = dynamic_soup.select_one(sel)
                    if content_div:
                        paragraphs = content_div.find_all("p")
                        body = " ".join(
                            p.get_text(strip=True) for p in paragraphs
                            if len(p.get_text(strip=True)) > 20
                        )
                        if body:
                            break
                if not body:
                    body = self._extract_text_after_headline(dynamic_soup, title)

        if not body or len(body) < 50:
            logger.debug(f"[standard] Skipping article with empty/short body: {url}")
            return None

        published_at = self._parse_date(soup)
        full_text = f"{title}. {body}".strip()
        if not any(kw in full_text.lower() for kw in POLITICAL_KEYWORDS):
            logger.debug(f"[standard] Skipping article without political keywords after parse: {url}")
            return None

        return {
            "text": full_text[:5000],
            "url": url,
            "published_at": published_at,
            "language": "en",
        }

    def _extract_text_after_headline(self, soup: BeautifulSoup, title: str) -> str:
        """
        Standard's premium pages often expose only a short teaser after the H1
        and before the paywall block. Walk forward from the headline in DOM order
        and collect those visible text fragments.
        """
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
            if any(marker.lower() in cleaned.lower() for marker in PREMIUM_STOP_MARKERS):
                break
            if cleaned.startswith("By ") or cleaned.startswith("[") or cleaned.startswith("Share this article"):
                continue
            if len(cleaned) < 25:
                continue

            if not text_parts or cleaned != text_parts[-1]:
                text_parts.append(cleaned)

            if len(text_parts) >= 6:
                break

        return " ".join(text_parts).strip()

    def _parse_date(self, soup: BeautifulSoup) -> Optional[datetime]:
        # Method 1: <time> tag
        time_tag = soup.find("time")
        if time_tag and time_tag.get("datetime"):
            try:
                return datetime.fromisoformat(time_tag["datetime"].replace("Z", "+00:00"))
            except Exception:
                pass

        # Method 2: meta tag
        meta = soup.find("meta", property="article:published_time")
        if meta and meta.get("content"):
            try:
                return datetime.fromisoformat(meta["content"].replace("Z", "+00:00"))
            except Exception:
                pass

        # Method 3: span with date-published class
        for sel in [".date-published", ".article-date", ".published-date", ".entry-date"]:
            span = soup.select_one(sel)
            if span:
                try:
                    from dateutil import parser as dateparser
                    return dateparser.parse(span.get_text(strip=True))
                except Exception:
                    pass

        return None
