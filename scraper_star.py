"""
scraper_star.py
---------------
SITE: The Star Kenya (the-star.co.ke)
TECH: Requests + BeautifulSoup (static HTML)
SCHEDULE: Every 60 minutes (Tier 2 in blueprint)

=== HOW THE SITE WORKS (as of 2025) ===
the-star.co.ke is a WordPress-powered Kenyan newspaper.
It is NOT behind Cloudflare Enterprise. Basic CDN, occasionally
behind Cloudflare Free tier which does NOT enable Bot Fight Mode by default.

>>> ANTI-BLOCKING STATUS: LOW RISK <<<
  - Requests + rotating UA works reliably.
  - Site infrastructure is modest — generous delays (4-8s) are respectful
    and avoid any soft-rate-limiting.
  - The Star is less aggressively scraped than Nation/Tuko so IP reputation
    issues are rare.

>>> HTML STRUCTURE (the-star.co.ke, 2025) <<<
  Listing page: /news/, /news/politics/
    - Article containers: <article> or <div class="td-block-row">
    - Title: <h3 class="entry-title"> > <a> (Newspaper theme variant)
    - Excerpt: <div class="td-excerpt">
    - Date: <time class="entry-date" datetime="...">

  Full article page:
    - Body: <div class="td-post-content"> or <div class="entry-content">
    - Date: <time class="entry-date" datetime="...">

WHAT MIGHT BREAK:
  - WordPress Newspaper theme update changing td- class names.
  - SSL certificate issues on the domain (has happened before).
Fix: Re-inspect in DevTools, update selectors below.

DEPLOYMENT NOTE:
  - Works reliably from any VPS or cloud provider.
  - If getting 429 responses, extend RATE_LIMIT_RANGE to (8.0, 15.0).
"""

import logging
from datetime import datetime
from typing import Optional

from bs4 import BeautifulSoup

from .base_scraper import BaseScraper

logger = logging.getLogger(__name__)

POLITICAL_KEYWORDS = [
    "ruto", "raila", "odinga", "uhuru", "kenyatta", "gachagua", "mudavadi",
    "wetangula", "karua", "parliament", "senate", "government", "county",
    "governor", "mp ", "mps ", "cabinet", "minister", "hustler", "azimio",
    "kenya kwanza", "jubilee", "odm", "election", "vote", "tax",
    "finance bill", "budget", "protest", "maandamano", "police", "corruption",
    "iebc", "senator", "political", "rally", "coalition", "nomination",
    "cs ", "dp ", "president", "jubilee", "wiper", "ford kenya",
]

LISTING_URLS = [
    "https://www.the-star.co.ke/news/",
    "https://www.the-star.co.ke/news/politics/",
    "https://www.the-star.co.ke/counties/",
]

MAX_ARTICLES_PER_RUN = 25


class StarScraper(BaseScraper):
    """
    Scraper for the-star.co.ke — static WordPress site.
    Uses Newspaper theme (td- CSS class prefix).
    """

    source_name = "star"
    source_type = "news_site"
    base_url = "https://www.the-star.co.ke"

    RATE_LIMIT_RANGE = (4.0, 8.0)

    def scrape(self) -> list[dict]:
        posts = []
        article_urls = self._get_article_urls()
        logger.info(f"[star] Found {len(article_urls)} candidate article URLs")

        for url in article_urls[:MAX_ARTICLES_PER_RUN]:
            post = self._scrape_article(url)
            if post:
                posts.append(post)

        return posts

    def _get_article_urls(self) -> list[str]:
        """Collect article URLs from Star listing pages."""
        urls = []

        for listing_url in LISTING_URLS:
            resp = self.fetch(listing_url)
            if not resp:
                continue

            soup = BeautifulSoup(resp.text, "html.parser")
            link_candidates = []

            # WordPress Newspaper theme: td-block articles
            for heading in soup.select("h3.entry-title, h3.td-module-title"):
                a = heading.find("a")
                if a:
                    link_candidates.append(a)

            # Generic WordPress article headings
            for article in soup.find_all("article"):
                for heading in article.find_all(["h2", "h3"]):
                    a = heading.find("a")
                    if a:
                        link_candidates.append(a)

            # Category links containing year patterns
            for a in soup.find_all("a", href=True):
                href = a["href"]
                if "the-star.co.ke" in href and ("/2024/" in href or "/2025/" in href or "/2026/" in href):
                    if len(a.get_text(strip=True)) > 10:
                        link_candidates.append(a)

            for link in link_candidates:
                href = link.get("href", "")
                title_text = link.get_text(strip=True).lower()

                if not href or len(title_text) < 5:
                    continue
                if not any(kw in title_text for kw in POLITICAL_KEYWORDS):
                    continue
                if not href.startswith("http"):
                    href = self.base_url + href
                if "the-star.co.ke" not in href:
                    continue
                if href not in urls:
                    urls.append(href)

        return urls

    def _scrape_article(self, url: str) -> Optional[dict]:
        """Fetch and parse a single Star article."""
        resp = self.fetch(url)
        if not resp:
            return None

        soup = BeautifulSoup(resp.text, "html.parser")

        # Title
        title = ""
        for sel in [
            "h1.td-post-title",
            "h1.entry-title",
            "h1[itemprop='headline']",
            "h1",
        ]:
            tag = soup.select_one(sel)
            if tag:
                title = tag.get_text(strip=True)
                break

        # Body — Newspaper theme uses td-post-content
        body = ""
        for sel in [
            "div.td-post-content",
            "div.entry-content",
            "[itemprop='articleBody']",
            "div.article-content",
        ]:
            content_div = soup.select_one(sel)
            if content_div:
                for noise in content_div.find_all(["script", "style", "aside", "figure", "figcaption", "nav"]):
                    noise.decompose()
                # Remove related posts / share widgets
                for noise in content_div.select(".td-post-sharing, .related-posts, .wp-caption"):
                    noise.decompose()
                paragraphs = content_div.find_all("p")
                body = " ".join(
                    p.get_text(strip=True) for p in paragraphs
                    if len(p.get_text(strip=True)) > 30
                )
                if body:
                    break

        if not body:
            meta = soup.find("meta", {"name": "description"}) or soup.find("meta", property="og:description")
            if meta and meta.get("content"):
                body = meta["content"]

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
        # Newspaper theme: <time class="entry-date" datetime="...">
        time_tag = soup.find("time", class_="entry-date")
        if time_tag and time_tag.get("datetime"):
            try:
                return datetime.fromisoformat(time_tag["datetime"].replace("Z", "+00:00"))
            except Exception:
                pass

        # Generic <time>
        time_tag = soup.find("time")
        if time_tag and time_tag.get("datetime"):
            try:
                return datetime.fromisoformat(time_tag["datetime"].replace("Z", "+00:00"))
            except Exception:
                pass

        # Meta tag
        meta = soup.find("meta", property="article:published_time")
        if meta and meta.get("content"):
            try:
                return datetime.fromisoformat(meta["content"].replace("Z", "+00:00"))
            except Exception:
                pass

        return None