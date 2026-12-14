"""Fetch published Help Center articles via the public Zendesk API and write Markdown."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, List, Optional

import requests

from .markdown import build_document, content_hash, slugify

log = logging.getLogger(__name__)

BASE_URL = "https://support.optisigns.com"
ARTICLES_ENDPOINT = "/api/v2/help_center/{locale}/articles.json"


@dataclass
class Article:
    id: int
    title: str
    url: str
    slug: str
    updated_at: str
    markdown: str

    @property
    def filename(self) -> str:
        return f"{self.slug}.md"

    @property
    def hash(self) -> str:
        return content_hash(self.markdown)


def _get(session: requests.Session, url: str, retries: int = 4) -> dict:
    for attempt in range(retries):
        try:
            resp = session.get(url, timeout=30)
            if resp.status_code == 429 or resp.status_code >= 500:
                raise requests.HTTPError(f"HTTP {resp.status_code}", response=resp)
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as exc:
            if attempt == retries - 1:
                raise
            wait = 2 ** attempt
            log.warning("GET %s failed (%s); retrying in %ss", url, exc, wait)
            time.sleep(wait)
    raise RuntimeError("unreachable")


def iter_raw_articles(locale: str = "en-us", base_url: str = BASE_URL,
                      session: Optional[requests.Session] = None) -> Iterator[dict]:
    """Yield raw article JSON objects, following `next_page` pagination."""
    session = session or requests.Session()
    session.headers.setdefault("User-Agent", "kbsync/1.0")
    url: Optional[str] = f"{base_url}{ARTICLES_ENDPOINT.format(locale=locale)}?per_page=100&sort_by=created_at&sort_order=asc"
    while url:
        data = _get(session, url)
        for raw in data.get("articles", []):
            yield raw
        url = data.get("next_page")


def to_article(raw: dict) -> Article:
    return Article(
        id=int(raw["id"]),
        title=(raw.get("title") or "").strip(),
        url=raw["html_url"],
        slug=slugify(raw["html_url"]),
        updated_at=raw.get("updated_at") or "",
        markdown=build_document(raw),
    )


def scrape(limit: int = 0, locale: str = "en-us") -> List[Article]:
    """Return published articles converted to Markdown (`limit=0` means all)."""
    articles: List[Article] = []
    for raw in iter_raw_articles(locale=locale):
        if raw.get("draft") or not raw.get("body"):
            continue
        articles.append(to_article(raw))
        if limit and len(articles) >= limit:
            break
    log.info("Scraped %d published articles", len(articles))
    return articles


def write_markdown(articles: List[Article], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for art in articles:
        (out_dir / art.filename).write_text(art.markdown, encoding="utf-8")
    log.info("Wrote %d Markdown files to %s", len(articles), out_dir)
