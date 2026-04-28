"""
scraper_kenyans.py
------------------
SITE: Kenyans.co.ke
TECH: Requests + BeautifulSoup (static HTML)
SCHEDULE: Every 30 minutes (Tier 1 in blueprint)

=== HOW THE SITE WORKS (as of 2025) ===
Kenyans.co.ke is a straightforward WordPress-based news site.
It serves FULLY RENDERED HTML — no JavaScript is needed to see article text.
The site does NOT use Cloudflare under normal conditions, though it may
show a brief JS challenge during traffic spikes. In practice, a clean
requests.get() with a realistic User-Agent will return content 95%+ of
the time from a VPS/server IP.

HTML structure (inspect with DevTools):
  - Article list page: <article class="post-..."> blocks
  - Each article has:
      h2.entry-title > a[href]        → title + URL
      span.entry-date                 → published date
      div.entry-summary / p           → excerpt text
  - Full article page:
      div.entry-content > p           → body paragraphs

STRATEGY: Scrape the /news listing page, collect article URLs,
then fetch each article's full text. We only scrape the first 2 pages
per run to stay polite and because articles older than ~2 hours are
already in the DB from the previous run.

ANTI-BLOCKING STATUS: LOW RISK
  - Kenyans.co.ke is a Kenyan site with moderate traffic infrastructure.
  - It is NOT on Cloudflare Enterprise or Akamai.
  - Rotating UA + 3-6s delays is more than enough.
  - Do NOT hammer it — max 20 articles per run is sensible.

WHAT MIGHT BREAK:
  - WordPress theme update changing CSS class names.
  - Server-side maintenance (503).
  - The site going behind Cloudflare if they get DDOS'd (unlikely but possible).
Fix: re-inspect the article HTML with DevTools and update CSS selectors below.
"""

import logging
from datetime import datetime
from typing import Optional

from bs4 import BeautifulSoup

from .base_scraper import BaseScraper

logger = logging.getLogger(__name__)

# Pages to scrape per run. 2 pages × ~12 articles = ~24 articles max.
# That is enough for a 30-min window without hammering the server.
PAGES_TO_SCRAPE = 2
MAX_ARTICLES_PER_RUN = 5

# Only scrape articles that contain these political keywords in the title.
# This avoids pulling in entertainment/sports noise.
POLITICAL_KEYWORDS = [
    "ruto", "raila", "odinga", "uhuru", "kenyatta", "gachagua", "mudavadi",
    "wetangula", "karua", "oparanya", "wajir", "parliament", "senate",
    "government", "county", "governor", "mp ", "mps ", "cabinet", "cs ",
    "minister", "hustler", "azimio", "kenya kwanza", "jubilee", "odm",
    "election", "ballot", "vote", "tax", "finance bill", "budget",
    "protest", "maandamano", "police", "security", "corruption", "iebc",
    "ward", "subcounty", "senator", "speaker",
]


class KenyansScraper(BaseScraper):
    """Scraper for Kenyans.co.ke — static HTML, BeautifulSoup."""

    source_name = "kenyans"
    source_type = "news_site"
    base_url = "https://www.kenyans.co.ke"

    def scrape(self) -> list[dict]:
        posts = []
        article_urls = self._get_article_urls()
        logger.info(f"[kenyans] Found {len(article_urls)} candidate article URLs")

        for url in article_urls:
            post = self._scrape_article(url)
            if post:
                posts.append(post)

        return posts

    def _get_article_urls(self) -> list[str]:
        """Collect article URLs from the /news listing pages."""
        urls = []
        for page_num in range(1, PAGES_TO_SCRAPE + 1):
            if page_num == 1:
                list_url = f"{self.base_url}/news"
            else:
                list_url = f"{self.base_url}/news?page={page_num}"

            resp = self.fetch(list_url)
            soups = []
            if resp:
                static_soup = BeautifulSoup(resp.text, "html.parser")
                soups.append(static_soup)
                logger.debug(f"[kenyans] Static listing fetched: {list_url} len={len(resp.text)}")
            urls_before = len(urls)
            used_dynamic = False

            if not soups:
                dynamic_soup = self.fetch_dynamic_soup(list_url)
                if dynamic_soup:
                    soups.append(dynamic_soup)
                    used_dynamic = True

            for soup in soups:
                candidates = []
                candidates.extend(soup.select("h1 a[href], h2 a[href], h3 a[href]"))
                candidates.extend(soup.select("a[href*='/news/']"))

                for href in self.extract_json_ld_links(
                    soup,
                    allowed_domain="kenyans.co.ke",
                    allowed_paths=("/news/",),
                ):
                    urls.append(href)

                logger.debug(
                    f"[kenyans] listing={list_url} heading_candidates={len(candidates)} total_urls_so_far={len(urls)}"
                )

                for link in candidates:
                    href = link.get("href", "")
                    title_text = link.get_text(strip=True)
                    if not href or len(title_text) < 8:
                        continue

                    if not href.startswith("http"):
                        href = self.base_url + href
                    if "/news/" not in href:
                        continue
                    if href.rstrip("/") == list_url.rstrip("/"):
                        continue
                    if any(token in href for token in ("/news?page=", "/news?")):
                        continue
                    if href not in urls:
                        urls.append(href)

            if len(urls) == urls_before and not used_dynamic:
                dynamic_soup = self.fetch_dynamic_soup(list_url)
                if dynamic_soup:
                    logger.info(f"[kenyans] Static parse yielded 0 URLs for {list_url}; trying dynamic DOM")
                    candidates = []
                    candidates.extend(dynamic_soup.select("h1 a[href], h2 a[href], h3 a[href], h4 a[href]"))
                    candidates.extend(dynamic_soup.select("a[href*='/news/']"))
                    for href in self.extract_json_ld_links(
                        dynamic_soup,
                        allowed_domain="kenyans.co.ke",
                        allowed_paths=("/news/",),
                    ):
                        if href not in urls:
                            urls.append(href)
                    for link in candidates:
                        href = link.get("href", "")
                        if not href:
                            continue
                        if not href.startswith("http"):
                            href = self.base_url + href
                        if "/news/" not in href:
                            continue
                        if href.rstrip("/") == list_url.rstrip("/"):
                            continue
                        if any(token in href for token in ("/news?page=", "/news?")):
                            continue
                        if href not in urls:
                            urls.append(href)

        return urls[:MAX_ARTICLES_PER_RUN]

    def _scrape_article(self, url: str) -> Optional[dict]:
        """Fetch and parse a single article page."""
        resp = self.fetch(url)
        if not resp:
            return None

        soup = BeautifulSoup(resp.text, "html.parser")

        # --- Extract title ---
        title = ""
        for sel in ["h1.entry-title", "h1.article-title", "h1"]:
            tag = soup.select_one(sel)
            if tag:
                title = tag.get_text(strip=True)
                break

        # --- Extract body text ---
        body = ""
        for sel in [
            "div.entry-content",
            "div.article-content",
            "div.post-content",
            "article",
            "main",
        ]:
            content_div = soup.select_one(sel)
            if not content_div:
                continue
            # Remove script/style noise
            for tag in content_div.find_all(["script", "style", "aside", "nav"]):
                tag.decompose()
            paragraphs = content_div.find_all("p")
            body = " ".join(p.get_text(strip=True) for p in paragraphs if len(p.get_text(strip=True)) > 30)
            if body:
                break

        if not body:
            dynamic_soup = self.fetch_dynamic_soup(url)
            if dynamic_soup:
                for sel in [
                    "div.entry-content",
                    "div.article-content",
                    "div.post-content",
                    "article",
                    "main",
                ]:
                    content_div = dynamic_soup.select_one(sel)
                    if not content_div:
                        continue
                    paragraphs = content_div.find_all("p")
                    body = " ".join(p.get_text(strip=True) for p in paragraphs if len(p.get_text(strip=True)) > 30)
                    if body:
                        break

        if not body:
            logger.debug(f"[kenyans] No body text found at {url}")
            return None

        # --- Extract published date ---
        published_at = self._parse_date(soup)

        # Combine title + body for sentiment analysis
        full_text = f"{title}. {body}".strip()
        if len(full_text) < 50:
            logger.debug(f"[kenyans] Parsed article too short: {url}")
            return None
        if not any(kw in full_text.lower() for kw in POLITICAL_KEYWORDS):
            logger.debug(f"[kenyans] Parsed article not political enough: {url}")
            return None

        return {
            "text": full_text[:5000],  # cap at 5k chars
            "url": url,
            "published_at": published_at,
            "language": "en",  # Kenyans.co.ke is primarily English
        }

    def _parse_date(self, soup: BeautifulSoup) -> Optional[datetime]:
        """Try multiple date patterns used by WordPress themes."""
        # Method 1: <time datetime="...">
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

        return None
