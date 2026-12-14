"""Scrape the Help Center and sync the delta into a Gemini File Search store. Runs once, then exits."""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

from kb.scraper import scrape, write_markdown

log = logging.getLogger("kbsync")


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", default=os.getenv("OUT_DIR", "articles"), help="Markdown output folder")
    p.add_argument("--limit", type=int, default=int(os.getenv("MAX_ARTICLES", "0")), help="0 = all articles")
    p.add_argument("--scrape-only", action="store_true", help="Write Markdown, skip the upload")
    return p.parse_args(argv)


def main(argv=None) -> int:
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        stream=sys.stdout)
    for noisy in ("httpx", "httpx2", "httpcore", "google_genai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    args = parse_args(argv)
    started = time.time()

    articles = scrape(limit=args.limit)
    write_markdown(articles, Path(args.out))
    if args.scrape_only:
        log.info("Scrape-only run finished: %d articles", len(articles))
        return 0

    api_key = os.getenv("API_KEY") or os.getenv("GEMINI_API_KEY")
    if not api_key:
        log.error("Set API_KEY (or GEMINI_API_KEY) to upload, or pass --scrape-only")
        return 2

    from google import genai
    from kb.uploader import FileSearchSync

    sync = FileSearchSync(
        genai.Client(api_key=api_key),
        store_name=os.getenv("STORE_NAME", "optibot-kb"),
        store_id=os.getenv("STORE_ID") or None,
    )
    # Only prune articles missing upstream when we scraped everything.
    stats = sync.sync(articles, prune=args.limit == 0)
    stats["scraped"] = len(articles)
    stats["store_id"] = sync.store_id
    stats["seconds"] = round(time.time() - started, 1)

    log.info("Run summary: added=%(added)d updated=%(updated)d skipped=%(skipped)d removed=%(removed)d "
             "files_embedded=%(files_embedded)d chunks_embedded=%(chunks_embedded)d", stats)
    print(json.dumps({"run_summary": stats}))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        log.exception("Run failed")
        sys.exit(1)
