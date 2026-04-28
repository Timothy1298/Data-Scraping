"""
scraper_youtube.py
------------------
SITE: YouTube (youtube.com) — Political channel comment sections
TECH: yt-dlp (primary) → YouTube Data API v3 (fallback, free tier)
SCHEDULE: Every 12 hours (Tier 5 — slowest frequency in blueprint)

=== HOW YOUTUBE SCRAPING WORKS (2025) ===

YouTube does NOT have a traditional HTML page you can scrape with BeautifulSoup.
Comments especially are loaded entirely via JavaScript and internal API calls.
There are two viable options:

Option 1: yt-dlp (RECOMMENDED — free, no API key needed)
  - yt-dlp is an open-source tool that can extract video metadata AND comments.
  - It works by mimicking the YouTube client requests (InnerTube API).
  - No API key needed. Works reliably from any VPS.
  - Rate limited by YouTube after ~200 comment fetches/hour from same IP.
  - Install: pip install yt-dlp
  - Comment extraction: yt-dlp --write-comments --skip-download URL

Option 2: YouTube Data API v3 (fallback)
  - Google provides a free API with 10,000 units/day quota.
  - CommentThreads.list costs 1 unit per request (returns 20 comments).
  - So: 10,000 units = ~10,000 comment pages = ~200,000 comments/day.
  - Requires a Google Cloud project + API key (free to create).
  - Most reliable option when yt-dlp is blocked.
  - API key: https://console.developers.google.com/

>>> WHAT WE SCRAPE <<<
Kenyan political YouTube channels (public videos only):
  - NTV Kenya: UCkIGqkFmhTrxzVBlcRHp1KQ
  - Citizen TV Kenya: UCer4LCDS3d2sI0ZYp9s6Lkw
  - K24 TV: UCkIGqkFmhTrxzVBlcRHp1KQ  (verify ID)
  - KTN News Kenya: UCtKHAoJi_mYr20M_Tk7_L4w
  - The Standard Kenya: UCF_UIwWX6gH6A8ZRXK7LGKg
  - Jeff Koinange Live (JKL): Political interview channel
  - Xtian Dela: Popular Kenyan political commentator
  - Churchill Show: (entertainment, skip unless political)
  - Njonjo Mue / Boniface Mwangi: Civil society commentary

We target:
  1. Latest videos (last 48 hours) from each channel
  2. Comments on those videos — political sentiment source
  3. Video descriptions (usually contain article summaries)

WHAT COMMENTS GIVE US:
  - Raw, unfiltered public opinion
  - Kenyan Swahili + Sheng language samples
  - Geographic hints ("we in Kisumu...", "watu wa Nairobi...")
  - Emotional intensity (anger, support, humor)

INSTALL:
  pip install yt-dlp google-api-python-client

DEPLOY NOTE:
  - yt-dlp works fine on Render/Railway.
  - For comment extraction, it internally calls YouTube's InnerTube API.
  - YouTube may throttle from datacenter IPs — if so, use API v3 fallback.
  - Run this scraper on its own schedule (12hr) to avoid burning quota.
"""

import json
import logging
import os
import random
import subprocess
import tempfile
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

from .base_scraper import BaseScraper

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent
DEFAULT_COOKIE_FILE = ROOT / "cookies.txt"

# ---------------------------------------------------------------------------
# Target YouTube channels (Channel IDs — verified as of 2025)
# ---------------------------------------------------------------------------
TARGET_CHANNELS = [
    {"name": "NTV Kenya",        "id": "UCqBJ47FjJcl61fmSbcadAVg"},
    {"name": "Citizen TV Kenya", "id": "UChBQgieUidXV1CmDxSdRm3g"},
    {"name": "KTN News Kenya",   "id": "UCKVsdeoHExltrWMuK0hOWmg"},
    {"name": "K24 TV",           "id": "UCt3SE-Mvs3WwP7UW-PiFdqQ"},
    {"name": "The Standard KE",  "id": "UC16niRr50-MSBwiO3YDb3RA"},
    {"name": "Xtian Dela",       "id": "UCNo_3PGL9AzO9aJ5N426GQQ"},
]

POLITICAL_KEYWORDS = [
    "ruto", "raila", "odinga", "uhuru", "kenyatta", "gachagua", "mudavadi",
    "wetangula", "karua", "parliament", "senate", "government", "county",
    "governor", "mp ", "cabinet", "minister", "hustler", "azimio",
    "kenya kwanza", "jubilee", "odm", "election", "vote", "tax",
    "finance bill", "budget", "protest", "maandamano", "police", "corruption",
    "iebc", "senator", "political", "rally", "coalition", "serikali",
    "ufisadi", "waziri", "bunge", "rais", "gavana", "kura", "siasa",
]

# How many recent videos per channel to process
VIDEOS_PER_CHANNEL = 2

# Max comments per video
MAX_COMMENTS_PER_VIDEO = 50

# Only comments from last N hours
MAX_AGE_HOURS = 48


class YouTubeScraper(BaseScraper):
    """
    YouTube comment scraper.
    Primary: yt-dlp (no API key).
    Fallback: YouTube Data API v3 (requires YOUTUBE_API_KEY in .env).
    """

    source_name = "youtube"
    source_type = "youtube"
    base_url = "https://www.youtube.com"

    # YouTube is slow — long delays between requests
    RATE_LIMIT_RANGE = (8.0, 15.0)

    def __init__(self):
        super().__init__()
        self.youtube_api_key = os.environ.get("YOUTUBE_API_KEY", "")
        self.cookie_file = Path(os.environ.get("YOUTUBE_COOKIE_FILE", DEFAULT_COOKIE_FILE))
        self._ytdlp_available = self._check_ytdlp()

    def _check_ytdlp(self) -> bool:
        """Check if yt-dlp binary is available."""
        try:
            result = subprocess.run(
                ["yt-dlp", "--version"],
                capture_output=True, text=True, timeout=10
            )
            if result.returncode == 0:
                logger.info(f"[youtube] yt-dlp version: {result.stdout.strip()}")
                return True
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass
        # Try pip-installed version
        try:
            import yt_dlp
            logger.info("[youtube] yt-dlp Python package available")
            return True
        except ImportError:
            logger.warning("[youtube] yt-dlp not found — will try YouTube API")
            return False

    def _get_ytdlp_cookie_opts(self) -> dict:
        """Use a workspace cookie file when available to reduce bot challenges."""
        if self.cookie_file.exists() and self.cookie_file.stat().st_size > 0:
            logger.info(f"[youtube] Using cookie file: {self.cookie_file}")
            return {"cookiefile": str(self.cookie_file)}
        logger.warning(
            f"[youtube] Cookie file not found or empty: {self.cookie_file}. "
            "yt-dlp may hit YouTube bot verification."
        )
        return {}

    # ------------------------------------------------------------------
    # Main entry
    # ------------------------------------------------------------------

    def scrape(self) -> list[dict]:
        posts = []
        cutoff = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE_HOURS)

        for channel in TARGET_CHANNELS:
            logger.info(f"[youtube] Processing channel: {channel['name']}")
            try:
                channel_posts = self._scrape_channel(channel, cutoff)
                posts.extend(channel_posts)
                logger.info(f"[youtube] Got {len(channel_posts)} posts from {channel['name']}")
            except Exception as e:
                logger.error(f"[youtube] Error on channel {channel['name']}: {e}", exc_info=True)
            # Polite delay between channels
            time.sleep(random.uniform(10.0, 20.0))

        return posts

    def _scrape_channel(self, channel: dict, cutoff: datetime) -> list[dict]:
        """Process one channel — get recent videos then their comments."""
        if self._ytdlp_available:
            try:
                return self._scrape_channel_ytdlp(channel, cutoff)
            except Exception as e:
                logger.warning(f"[youtube/ytdlp] Failed for {channel['name']}: {e}")

        if self.youtube_api_key:
            try:
                return self._scrape_channel_api(channel, cutoff)
            except Exception as e:
                logger.warning(f"[youtube/api] Failed for {channel['name']}: {e}")

        logger.error(f"[youtube] Both methods failed for {channel['name']}")
        return []

    # ------------------------------------------------------------------
    # Method 1: yt-dlp
    # ------------------------------------------------------------------

    def _scrape_channel_ytdlp(self, channel: dict, cutoff: datetime) -> list[dict]:
        """
        Use yt-dlp Python API to extract video metadata + comments.

        yt-dlp options used:
          - extract_flat: get video list without downloading
          - writecomments: include comments in the info dict
          - getcomments: max number of comments to fetch
          - playlistend: only first N videos from channel

        yt-dlp returns comments as a list of dicts in info_dict['comments']:
          {
            "id": "...",
            "text": "comment text",
            "timestamp": 1700000000,
            "author": "username",
            "parent": "root" or parent_id
          }
        """
        try:
            import yt_dlp
        except ImportError:
            raise RuntimeError("yt-dlp not installed: pip install yt-dlp")

        posts = []
        channel_url = f"https://www.youtube.com/channel/{channel['id']}/videos"

        # Step 1: Get list of recent videos from the channel
        ydl_opts_list = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": "in_playlist",
            "playlistend": VIDEOS_PER_CHANNEL,
            "ignoreerrors": True,
        }
        ydl_opts_list.update(self._get_ytdlp_cookie_opts())

        video_urls = []
        try:
            with yt_dlp.YoutubeDL(ydl_opts_list) as ydl:
                info = ydl.extract_info(channel_url, download=False)
                if info and "entries" in info:
                    for entry in info["entries"]:
                        if entry and entry.get("id"):
                            video_urls.append(f"https://www.youtube.com/watch?v={entry['id']}")
        except Exception as e:
            logger.warning(f"[youtube/ytdlp] Could not get video list for {channel['name']}: {e}")
            return []

        logger.info(f"[youtube/ytdlp] Found {len(video_urls)} videos for {channel['name']}")

        # Step 2: For each video, get comments
        for video_url in video_urls[:VIDEOS_PER_CHANNEL]:
            try:
                video_posts = self._extract_video_comments_ytdlp(
                    video_url, channel["name"], cutoff
                )
                posts.extend(video_posts)
                time.sleep(random.uniform(*self.RATE_LIMIT_RANGE))
            except Exception as e:
                logger.warning(f"[youtube/ytdlp] Comment error on {video_url}: {e}")
                continue

        return posts

    def _extract_video_comments_ytdlp(
        self,
        video_url: str,
        channel_name: str,
        cutoff: datetime
    ) -> list[dict]:
        """Extract and filter political comments from a single YouTube video."""
        try:
            import yt_dlp
        except ImportError:
            return []

        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "writecomments": True,
            "getcomments": MAX_COMMENTS_PER_VIDEO,
            "skip_download": True,
            "ignoreerrors": True,
        }
        ydl_opts.update(self._get_ytdlp_cookie_opts())

        posts = []
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(video_url, download=False)

            if not info:
                return []

            # Extract video description as a post too
            title = info.get("title", "")
            description = info.get("description", "")
            upload_timestamp = info.get("timestamp")
            video_published_at = None
            if upload_timestamp:
                video_published_at = datetime.fromtimestamp(upload_timestamp, tz=timezone.utc)

            # Add video title+description as a post
            video_text = f"{title}. {description}".strip()
            if len(video_text) > 50 and any(kw in video_text.lower() for kw in POLITICAL_KEYWORDS):
                posts.append({
                    "text": video_text[:5000],
                    "url": video_url,
                    "published_at": video_published_at,
                    "language": "en",
                })

            # Process comments
            comments = info.get("comments") or []
            logger.debug(f"[youtube/ytdlp] {len(comments)} comments on {video_url}")

            for comment in comments:
                text = comment.get("text", "").strip()
                if len(text) < 15:
                    continue

                # Political filter
                if not any(kw in text.lower() for kw in POLITICAL_KEYWORDS):
                    continue

                timestamp = comment.get("timestamp")
                published_at = None
                if timestamp:
                    published_at = datetime.fromtimestamp(timestamp, tz=timezone.utc)
                    if published_at < cutoff:
                        continue

                comment_id = comment.get("id", "")
                comment_url = f"{video_url}&lc={comment_id}" if comment_id else video_url

                # Detect language hint (Swahili markers)
                language = "en"
                swahili_markers = ["serikali", "watu", "bunge", "hii", "kabisa", "sana", "hakuna"]
                if any(m in text.lower() for m in swahili_markers):
                    language = "sw"

                posts.append({
                    "text": text[:5000],
                    "url": comment_url,
                    "published_at": published_at,
                    "language": language,
                })

        except Exception as e:
            logger.error(f"[youtube/ytdlp] Error extracting {video_url}: {e}")

        return posts

    # ------------------------------------------------------------------
    # Method 2: YouTube Data API v3
    # ------------------------------------------------------------------

    def _scrape_channel_api(self, channel: dict, cutoff: datetime) -> list[dict]:
        """
        YouTube Data API v3 approach.
        Requires YOUTUBE_API_KEY environment variable.

        Quota cost:
          - search.list (get videos): 100 units per call
          - commentThreads.list (get comments): 1 unit per call (20 comments)
          - Daily free quota: 10,000 units
          - So: ~98 comment pages/day (careful management needed)
        """
        if not self.youtube_api_key:
            raise RuntimeError("YOUTUBE_API_KEY not set in environment")

        try:
            from googleapiclient.discovery import build
            youtube = build("youtube", "v3", developerKey=self.youtube_api_key)
        except ImportError:
            raise RuntimeError("google-api-python-client not installed: pip install google-api-python-client")

        posts = []

        # Get recent videos from channel
        try:
            search_response = youtube.search().list(
                channelId=channel["id"],
                part="id,snippet",
                order="date",
                maxResults=VIDEOS_PER_CHANNEL,
                type="video",
                publishedAfter=cutoff.strftime("%Y-%m-%dT%H:%M:%SZ"),
            ).execute()
        except Exception as e:
            logger.error(f"[youtube/api] Search failed for {channel['name']}: {e}")
            return []

        for item in search_response.get("items", []):
            video_id = item["id"].get("videoId")
            if not video_id:
                continue

            snippet = item.get("snippet", {})
            title = snippet.get("title", "")
            description = snippet.get("description", "")
            video_url = f"https://www.youtube.com/watch?v={video_id}"

            # Add video post
            video_text = f"{title}. {description}".strip()
            if len(video_text) > 50 and any(kw in video_text.lower() for kw in POLITICAL_KEYWORDS):
                try:
                    published_at = datetime.fromisoformat(
                        snippet["publishedAt"].replace("Z", "+00:00")
                    )
                except Exception:
                    published_at = None
                posts.append({
                    "text": video_text[:5000],
                    "url": video_url,
                    "published_at": published_at,
                    "language": "en",
                })

            # Get comments for this video
            comment_posts = self._get_video_comments_api(youtube, video_id, video_url, cutoff)
            posts.extend(comment_posts)
            time.sleep(random.uniform(3.0, 6.0))

        return posts

    def _get_video_comments_api(
        self,
        youtube,
        video_id: str,
        video_url: str,
        cutoff: datetime
    ) -> list[dict]:
        """Fetch top-level comments for a video via YouTube API."""
        posts = []
        try:
            response = youtube.commentThreads().list(
                videoId=video_id,
                part="snippet",
                maxResults=min(MAX_COMMENTS_PER_VIDEO, 100),
                order="relevance",
                textFormat="plainText",
            ).execute()

            for item in response.get("items", []):
                top_comment = item["snippet"]["topLevelComment"]["snippet"]
                text = top_comment.get("textDisplay", "").strip()
                published_str = top_comment.get("publishedAt", "")

                if len(text) < 15:
                    continue
                if not any(kw in text.lower() for kw in POLITICAL_KEYWORDS):
                    continue

                published_at = None
                if published_str:
                    try:
                        published_at = datetime.fromisoformat(published_str.replace("Z", "+00:00"))
                        if published_at < cutoff:
                            continue
                    except Exception:
                        pass

                comment_id = item.get("id", "")
                comment_url = f"{video_url}&lc={comment_id}" if comment_id else video_url

                language = "en"
                swahili_markers = ["serikali", "watu", "bunge", "hii", "kabisa", "sana"]
                if any(m in text.lower() for m in swahili_markers):
                    language = "sw"

                posts.append({
                    "text": text[:5000],
                    "url": comment_url,
                    "published_at": published_at,
                    "language": language,
                })

        except Exception as e:
            logger.warning(f"[youtube/api] Comment fetch failed for {video_id}: {e}")

        return posts
