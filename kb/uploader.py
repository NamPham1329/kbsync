"""Sync Markdown articles into a Gemini File Search store, uploading only the delta.

State lives in the store itself: every document carries `custom_metadata`
(article_id, content_hash, updated_at, slug). A fresh container can therefore
compute the delta without any local state file or database.
"""
from __future__ import annotations

import io
import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .scraper import Article

log = logging.getLogger(__name__)

# Fixed-size chunking, explained in README. Gemini caps chunks at 512 tokens; 500
# fits roughly one "how-to" section, and 100 tokens of overlap keeps a numbered
# step list together across a boundary.
MAX_CHUNK_TOKENS = 500
CHUNK_OVERLAP_TOKENS = 100
CHUNKING_CONFIG = {
    "white_space_config": {
        "max_tokens_per_chunk": MAX_CHUNK_TOKENS,
        "max_overlap_tokens": CHUNK_OVERLAP_TOKENS,
    }
}
UPLOAD_WORKERS = 4
POLL_SECONDS = 2
POLL_TIMEOUT = 600


@dataclass
class RemoteFile:
    doc_name: str
    article_id: str
    content_hash: str


@dataclass
class Delta:
    added: List[Article] = field(default_factory=list)
    updated: List[Tuple[Article, List[str]]] = field(default_factory=list)  # (article, old doc names)
    skipped: List[Article] = field(default_factory=list)
    removed: List[str] = field(default_factory=list)  # docs no longer backed by an article

    @property
    def to_upload(self) -> List[Article]:
        return self.added + [a for a, _ in self.updated]


def plan_delta(articles: List[Article], remote: List[RemoteFile], prune: bool = True) -> Delta:
    """Pure function: decide what to add / replace / skip / remove."""
    by_article: Dict[str, List[RemoteFile]] = {}
    for rf in remote:
        by_article.setdefault(rf.article_id, []).append(rf)

    delta = Delta()
    seen = set()
    for art in articles:
        key = str(art.id)
        seen.add(key)
        existing = by_article.get(key, [])
        keep = next((rf for rf in existing if rf.content_hash == art.hash), None)
        if not existing:
            delta.added.append(art)
        elif keep:
            delta.skipped.append(art)
            # Clean up duplicates left by an interrupted earlier run.
            delta.removed.extend(rf.doc_name for rf in existing if rf is not keep)
        else:
            delta.updated.append((art, [rf.doc_name for rf in existing]))

    if prune:
        for key, files in by_article.items():
            if key not in seen:
                delta.removed.extend(rf.doc_name for rf in files)
    return delta


def estimate_chunks(text: str, encoder=None) -> int:
    """Chunks produced by fixed-size chunking with our size/overlap.

    The API does not report chunk counts, so we reproduce the arithmetic locally
    (tiktoken token counts are a close proxy for Gemini's tokenizer).
    """
    if encoder is None:
        import tiktoken
        encoder = tiktoken.get_encoding("cl100k_base")
    n = len(encoder.encode(text))
    if n <= MAX_CHUNK_TOKENS:
        return 1
    step = MAX_CHUNK_TOKENS - CHUNK_OVERLAP_TOKENS
    return 1 + math.ceil((n - MAX_CHUNK_TOKENS) / step)


def _meta(doc) -> Dict[str, str]:
    return {m.key: (m.string_value if m.string_value is not None else str(m.numeric_value))
            for m in (doc.custom_metadata or [])}


class FileSearchSync:
    def __init__(self, client, store_name: str = "optibot-kb", store_id: Optional[str] = None):
        self.client = client
        self.store_id = store_id or self._find_or_create(store_name)

    # ---- store / state -------------------------------------------------
    def _find_or_create(self, display_name: str) -> str:
        for store in self.client.file_search_stores.list():
            if store.display_name == display_name:
                log.info("Using existing File Search store %s (%s)", display_name, store.name)
                return store.name
        store = self.client.file_search_stores.create(config={"display_name": display_name})
        log.info("Created File Search store %s (%s)", display_name, store.name)
        return store.name

    def remote_files(self) -> List[RemoteFile]:
        out = []
        for doc in self.client.file_search_stores.documents.list(parent=self.store_id):
            meta = _meta(doc)
            state = str(getattr(doc, "state", "") or "")
            healthy = "ACTIVE" in state.upper() and "article_id" in meta
            # Failed/unknown docs get an empty hash so they are replaced or pruned.
            out.append(RemoteFile(doc.name, meta.get("article_id", f"orphan:{doc.name}"),
                                  meta.get("content_hash", "") if healthy else ""))
        return out

    # ---- upload --------------------------------------------------------
    def _upload_one(self, art: Article) -> bool:
        try:
            return self._upload_and_wait(art)
        except Exception as exc:
            log.error("Uploading %s failed: %s", art.filename, exc)
            return False

    def _upload_and_wait(self, art: Article) -> bool:
        op = self.client.file_search_stores.upload_to_file_search_store(
            file_search_store_name=self.store_id,
            file=io.BytesIO(art.markdown.encode("utf-8")),
            config={
                "display_name": art.filename,
                "mime_type": "text/markdown",
                "chunking_config": CHUNKING_CONFIG,
                "custom_metadata": [
                    {"key": "article_id", "string_value": str(art.id)},
                    {"key": "content_hash", "string_value": art.hash},
                    {"key": "updated_at", "string_value": art.updated_at},
                    {"key": "slug", "string_value": art.slug},
                ],
            },
        )
        deadline = time.time() + POLL_TIMEOUT
        while not op.done:
            if time.time() > deadline:
                log.error("Timed out embedding %s", art.filename)
                return False
            time.sleep(POLL_SECONDS)
            op = self.client.operations.get(op)
        if getattr(op, "error", None):
            log.error("Embedding %s failed: %s", art.filename, op.error)
            return False
        return True

    def upload(self, articles: List[Article]) -> int:
        """Upload + embed documents; returns how many failed."""
        if not articles:
            return 0
        with ThreadPoolExecutor(max_workers=UPLOAD_WORKERS) as pool:
            results = list(pool.map(self._upload_one, articles))
        failed = results.count(False)
        log.info("Embedded %d/%d documents", len(results) - failed, len(results))
        return failed

    def _delete_one(self, name: str) -> None:
        try:
            self.client.file_search_stores.documents.delete(name=name, config={"force": True})
        except Exception as exc:  # already gone is fine
            log.warning("Delete %s: %s", name, exc)

    def delete(self, doc_names: List[str]) -> None:
        if not doc_names:
            return
        with ThreadPoolExecutor(max_workers=UPLOAD_WORKERS) as pool:
            list(pool.map(self._delete_one, doc_names))
        log.info("Deleted %d superseded/removed documents", len(doc_names))

    # ---- orchestration -------------------------------------------------
    def sync(self, articles: List[Article], prune: bool = True) -> Dict[str, int]:
        delta = plan_delta(articles, self.remote_files(), prune=prune)
        uploads = delta.to_upload
        failed = self.upload(uploads)
        if failed:
            # Keep old versions so the bot never loses an article; the next run retries.
            raise RuntimeError(f"{failed} document(s) failed to embed; old versions kept")
        self.delete([name for _, old in delta.updated for name in old] + delta.removed)

        import tiktoken
        enc = tiktoken.get_encoding("cl100k_base")
        return {
            "added": len(delta.added),
            "updated": len(delta.updated),
            "skipped": len(delta.skipped),
            "removed": len(delta.removed),
            "files_embedded": len(uploads),
            "chunks_embedded": sum(estimate_chunks(a.markdown, enc) for a in uploads),
        }
