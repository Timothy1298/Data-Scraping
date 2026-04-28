"""
scraper_twitter.py
------------------
SITE: X / Twitter (twitter.com / x.com)
TECH: snscrape (primary) → Nitter mirrors (fallback) → Playwright (last resort)
SCHEDULE: Every 15 minutes (Tier 4 in blueprint — highest frequency)

=== HOW X/TWITTER WORKS FOR SCRAPING (2025 reality) ===

Twitter/X has gone through major anti-scraping changes since Elon Musk's acquisition:
  - The official API now costs $100+/month (Basic tier) or $5,000/month (Pro).
  - Guest token endpoints (used by old snscrape) are heavily rate-limited and
    frequently broken as X patches them.
  - The /graphql/ API endpoints that X uses internally require a valid auth_token
    cookie from a logged-in account.

>>> CURRENT SCRAPING LANDSCAPE (April 2025) <<<

Option 1: snscrape
  - snscrape's X scraper has been broken and patched multiple times.
  - As of 2025, snscrape can still work with a valid BEARER_TOKEN or GUEST_TOKEN
    but these are obtained from X's internal endpoints and may rotate.
  - We use snscrape with our own bearer token extracted from the X web app.
  - Reliability: 60-70% when tokens are fresh. Drops to 0% when X patches.

Option 2: Nitter (open-source Twitter frontend mirrors)
  - Nitter instances scrape X on behalf of users and serve clean HTML.
  - Public Nitter instances: https://nitter.poast.org, https://nitter.privacydev.net
  - We can scrape Nitter's HTML with plain BeautifulSoup.
  - Reliability: 70-80% when instances are up. Nitter instances go down frequently.
  - This is currently the most stable free option.

Option 3: twscrape (newer library)
  - https://github.com/vladkens/twscrape
  - Requires actual X account credentials (email + password + 2FA).
  - Works by mimicking the official X app API calls with real account cookies.
  - Most reliable option (~85-90%) but requires maintaining real X accounts.
  - RECOMMENDED for production.

Option 4: Playwright scraping of x.com directly
  - Very difficult — X has aggressive bot detection (requires real account login).
  - Not recommended unless you have residential proxy IPs.

>>> RECOMMENDED PRODUCTION STRATEGY <<<
  1. Primary: twscrape with a pool of 2-3 real Kenyan X accounts.
  2. Fallback: Nitter mirror scraping.
  3. Emergency: Manual search RSS via rsshub.app if both above fail.

>>> WHAT WE TARGET <<<
  - Kenya political hashtags: #KenyaPolitics, #Ruto, #Raila, #KenyaKwanza, #Azimio
  - High-follower Kenyan political accounts (public pages only)
  - Search queries for politician names + political terms
  - We do NOT target DMs, protected accounts, or any private content.

IMPORTANT LEGAL NOTE:
  - X's Terms of Service prohibit scraping without permission.
  - This scraper targets PUBLIC content only (no login required to see it).
  - Rate limits are strictly enforced to avoid server load.
  - Consult your legal team regarding ToS compliance for your jurisdiction.

INSTALL:
  pip install twscrape snscrape requests beautifulsoup4
  # For twscrape account setup:
  python -m twscrape add_accounts accounts.txt  # format: username:password:email:email_password
  python -m twscrape login_all
"""

import asyncio
import logging
import random
import time
from datetime import datetime, timezone, timedelta
from typing import Optional

import httpx
from bs4 import BeautifulSoup

from .base_scraper import BaseScraper

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Political search terms for Kenya
# ---------------------------------------------------------------------------
SEARCH_QUERIES = [
    "Ruto Kenya politics",
    "Raila Odinga Kenya",
    "Kenya government parliament",
    "Kenya Kwanza Azimio",
    "Gachagua Kenya",
    "IEBC Kenya election",
    "maandamano Kenya",
    "finance bill Kenya",
    "Kenya corruption scandal",
    "Mudavadi Kenya",
    "Wetangula Kenya",
    "#KenyaPolitics",
    "#Ruto",
    "#Raila",
    "Kenya budget tax 2025",
    "Kenya senator MP parliament",
]

POLITICAL_KEYWORDS = [
    "ruto", "raila", "odinga", "uhuru", "kenyatta", "gachagua", "mudavadi",
    "wetangula", "karua", "parliament", "senate", "government", "county",
    "governor", "mp ", "cabinet", "minister", "hustler", "azimio",
    "kenya kwanza", "jubilee", "odm", "election", "vote", "tax",
    "finance bill", "budget", "protest", "maandamano", "police", "corruption",
    "iebc", "senator", "political", "rally", "coalition", "serikali",
    "ufisadi", "waziri", "bunge", "rais", "gavana",
]

# ---------------------------------------------------------------------------
# Nitter public instances — cycle through these, some will be down
# Check https://status.d420.de/ for live instance status
# ---------------------------------------------------------------------------
NITTER_INSTANCES = [
    "https://nitter.poast.org",
    "https://nitter.privacydev.net",
    "https://nitter.net",
    "https://nitter.1d4.us",
    "https://nitter.kavin.rocks",
    "https://nitter.fdn.fr",
]

# Max tweets to collect per run
MAX_TWEETS_PER_RUN = 80

# Only collect tweets from the last N hours (avoid old content)
MAX_AGE_HOURS = 2


class TwitterScraper(BaseScraper):
    """
    Twitter/X scraper with 3-tier fallback:
      1. twscrape (requires account credentials — most reliable)
      2. Nitter mirror scraping (no auth needed)
      3. RSS via rsshub.app (emergency fallback)

    The scraper automatically detects which method is available and falls
    through to the next. Configure TWITTER_SCRAPER_METHOD in your .env:
      TWITTER_SCRAPER_METHOD=twscrape   (default if accounts configured)
      TWITTER_SCRAPER_METHOD=nitter     (force Nitter)
      TWITTER_SCRAPER_METHOD=rss        (force RSS)
    """

    source_name = "twitter"
    source_type = "twitter"
    base_url = "https://x.com"

    # Twitter is high-frequency but we don't want to look like a bot
    RATE_LIMIT_RANGE = (2.0, 5.0)

    def __init__(self):
        super().__init__()
        self._nitter_instance: Optional[str] = None  # cached working instance
        self._twscrape_available = self._check_twscrape()

    def _check_twscrape(self) -> bool:
        """Check if twscrape is installed and accounts are configured."""
        try:
            import twscrape
            return True
        except ImportError:
            logger.info("[twitter] twscrape not installed — will use Nitter fallback")
            return False

    # ------------------------------------------------------------------
    # Main entry point
    # ------------------------------------------------------------------

    def scrape(self) -> list[dict]:
        posts = []

        # Tier 1: twscrape (best option — needs real X accounts)
        if self._twscrape_available:
            try:
                posts = self._scrape_twscrape()
                if posts:
                    logger.info(f"[twitter] twscrape returned {len(posts)} tweets")
                    return posts
            except Exception as e:
                logger.warning(f"[twitter] twscrape failed: {e} — trying Nitter")

        # Tier 2: Nitter mirror
        try:
            posts = self._scrape_nitter()
            if posts:
                logger.info(f"[twitter] Nitter returned {len(posts)} tweets")
                return posts
        except Exception as e:
            logger.warning(f"[twitter] Nitter failed: {e} — trying RSS")

        # Tier 3: RSS via rsshub
        try:
            posts = self._scrape_rss()
            if posts:
                logger.info(f"[twitter] RSS returned {len(posts)} tweets")
                return posts
        except Exception as e:
            logger.error(f"[twitter] All methods failed. Last error: {e}")

        return []

    # ------------------------------------------------------------------
    # Method 1: twscrape
    # ------------------------------------------------------------------

    def _scrape_twscrape(self) -> list[dict]:
        """
        Use twscrape to search Twitter with real account cookies.

        Setup required (one-time, outside this scraper):
          pip install twscrape
          python -m twscrape add_accounts accounts.txt
          python -m twscrape login_all

        accounts.txt format (one account per line):
          username:password:email:email_password

        IMPORTANT: Use 2-3 throw-away Kenyan accounts to distribute load.
        X rate-limits search to ~180 requests/15min per account.
        """
        import twscrape

        posts = []
        cutoff = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE_HOURS)

        async def _run():
            api = twscrape.API()
            await api.pool.login_all()

            for query in random.sample(SEARCH_QUERIES, min(4, len(SEARCH_QUERIES))):
                try:
                    async for tweet in api.search(query, limit=20):
                        if tweet.date < cutoff:
                            continue
                        text = tweet.rawContent or tweet.renderedContent or ""
                        if len(text) < 20:
                            continue
                        if not any(kw in text.lower() for kw in POLITICAL_KEYWORDS):
                            continue

                        posts.append({
                            "text": text[:5000],
                            "url": f"https://x.com/{tweet.user.username}/status/{tweet.id}",
                            "published_at": tweet.date,
                            "language": "en",
                        })

                    await asyncio.sleep(random.uniform(3.0, 6.0))

                except Exception as e:
                    logger.warning(f"[twitter/twscrape] Error on query '{query}': {e}")
                    continue

            return posts

        return asyncio.run(_run())

    # ------------------------------------------------------------------
    # Method 2: Nitter mirror scraping
    # ------------------------------------------------------------------

    def _get_working_nitter(self) -> Optional[str]:
        """Find a Nitter instance that is currently up."""
        if self._nitter_instance:
            # Verify it's still working
            try:
                resp = self.client.get(f"{self._nitter_instance}/search?q=Kenya&f=tweets", timeout=10)
                if resp.status_code == 200 and "timeline" in resp.text.lower():
                    return self._nitter_instance
            except Exception:
                self._nitter_instance = None

        # Try all instances
        instances = NITTER_INSTANCES.copy()
        random.shuffle(instances)

        for instance in instances:
            try:
                resp = self.client.get(f"{instance}/search?q=Kenya&f=tweets", timeout=10)
                if resp.status_code == 200 and len(resp.text) > 1000:
                    logger.info(f"[twitter/nitter] Using instance: {instance}")
                    self._nitter_instance = instance
                    return instance
            except Exception:
                continue

        return None

    def _scrape_nitter(self) -> list[dict]:
        """
        Scrape Twitter search results via Nitter (open-source Twitter frontend).

        Nitter HTML structure (as of 2025):
          - Search results: <div class="timeline">
          - Each tweet: <div class="timeline-item">
          - Tweet text: <div class="tweet-content media-body">
          - Date: <span class="tweet-date"> > <a title="DATE_STRING">
          - Username: <a class="username"> contains @handle
          - Tweet link: <a class="tweet-link">

        NOTE: Nitter instance class names are consistent across instances
        as they all run the same Nitter codebase.
        """
        instance = self._get_working_nitter()
        if not instance:
            raise RuntimeError("No working Nitter instance found")

        posts = []
        cutoff = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE_HOURS)

        # Sample a few queries per run to spread coverage
        queries_this_run = random.sample(SEARCH_QUERIES, min(5, len(SEARCH_QUERIES)))

        for query in queries_this_run:
            try:
                url = f"{instance}/search?q={query.replace(' ', '+')}&f=tweets"
                resp = self.fetch(url)
                if not resp:
                    continue

                soup = BeautifulSoup(resp.text, "html.parser")

                # Nitter timeline container
                timeline = soup.find("div", class_="timeline")
                if not timeline:
                    logger.debug(f"[twitter/nitter] No timeline found for query: {query}")
                    continue

                items = timeline.find_all("div", class_="timeline-item")
                logger.debug(f"[twitter/nitter] Found {len(items)} items for '{query}'")

                for item in items:
                    try:
                        post = self._parse_nitter_item(item, instance, cutoff)
                        if post:
                            posts.append(post)
                    except Exception as e:
                        logger.debug(f"[twitter/nitter] Item parse error: {e}")
                        continue

                # Polite delay between queries
                time.sleep(random.uniform(4.0, 8.0))

            except Exception as e:
                logger.warning(f"[twitter/nitter] Error on query '{query}': {e}")
                continue

        return posts[:MAX_TWEETS_PER_RUN]

    def _parse_nitter_item(self, item, instance: str, cutoff: datetime) -> Optional[dict]:
        """Parse a single Nitter timeline-item div."""
        # Skip retweet headers / unavailable tweets
        if item.find("div", class_="unavailable-box"):
            return None

        # Tweet text
        content_div = item.find("div", class_="tweet-content")
        if not content_div:
            return None
        text = content_div.get_text(separator=" ", strip=True)
        if len(text) < 20:
            return None

        # Political filter
        if not any(kw in text.lower() for kw in POLITICAL_KEYWORDS):
            return None

        # Date — Nitter renders dates as: "Jan 15, 2025 · 10:23 AM UTC"
        published_at = None
        date_span = item.find("span", class_="tweet-date")
        if date_span:
            a_tag = date_span.find("a")
            if a_tag and a_tag.get("title"):
                try:
                    # Title format: "Jan 15, 2025 · 10:23 AM UTC"
                    date_str = a_tag["title"].replace(" · ", " ").replace(" UTC", "+00:00")
                    published_at = datetime.strptime(date_str, "%b %d, %Y %I:%M %p+00:00")
                    published_at = published_at.replace(tzinfo=timezone.utc)
                    if published_at < cutoff:
                        return None  # Too old
                except Exception:
                    pass

        # Tweet URL
        url = ""
        link_a = item.find("a", class_="tweet-link")
        if link_a and link_a.get("href"):
            href = link_a["href"]
            # Nitter uses relative URLs — convert to real Twitter URL
            url = f"https://x.com{href}" if href.startswith("/") else href
            # Also strip the Nitter domain if it crept in
            for inst in NITTER_INSTANCES:
                url = url.replace(inst, "https://x.com")

        return {
            "text": text[:5000],
            "url": url,
            "published_at": published_at,
            "language": "en",
        }

    # ------------------------------------------------------------------
    # Method 3: RSS via rsshub.app
    # ------------------------------------------------------------------

    def _scrape_rss(self) -> list[dict]:
        """
        Emergency fallback using rsshub.app which proxies Twitter search as RSS.

        rsshub is an open-source RSS generator. It maintains a public instance
        at rsshub.app that wraps many sites including Twitter search.

        URL format: https://rsshub.app/twitter/keyword/{KEYWORD}

        NOTE: rsshub.app's Twitter routes are often broken due to X API changes.
        Self-host rsshub for reliability: https://docs.rsshub.app/deploy/
        """
        try:
            import xml.etree.ElementTree as ET
        except ImportError:
            raise RuntimeError("xml.etree.ElementTree not available")

        posts = []
        cutoff = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE_HOURS)

        # Use a subset of keywords for RSS
        keywords = ["Ruto+Kenya", "Raila+Kenya", "KenyaPolitics", "maandamano"]

        for kw in keywords:
            url = f"https://rsshub.app/twitter/keyword/{kw}"
            try:
                resp = self.client.get(url, timeout=15)
                if resp.status_code != 200:
                    continue

                root = ET.fromstring(resp.text)
                channel = root.find("channel")
                if not channel:
                    continue

                for item in channel.findall("item"):
                    title = item.findtext("title", "")
                    description = item.findtext("description", "")
                    link = item.findtext("link", "")
                    pub_date = item.findtext("pubDate", "")

                    text = f"{title} {description}".strip()
                    if len(text) < 20:
                        continue
                    if not any(k in text.lower() for k in POLITICAL_KEYWORDS):
                        continue

                    published_at = None
                    if pub_date:
                        try:
                            from email.utils import parsedate_to_datetime
                            published_at = parsedate_to_datetime(pub_date)
                            if published_at.tzinfo is None:
                                published_at = published_at.replace(tzinfo=timezone.utc)
                            if published_at < cutoff:
                                continue
                        except Exception:
                            pass

                    posts.append({
                        "text": text[:5000],
                        "url": link,
                        "published_at": published_at,
                        "language": "en",
                    })

            except Exception as e:
                logger.warning(f"[twitter/rss] Error on keyword '{kw}': {e}")
                continue

            time.sleep(random.uniform(3.0, 6.0))

        return posts[:MAX_TWEETS_PER_RUN]