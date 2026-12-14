"""Ask OptiBot a question (Gemini + File Search over the synced store).

    python ask.py "How do I add a YouTube video?"
"""
from __future__ import annotations

import os
import re
import sys
from functools import lru_cache
from typing import Dict, List

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

SYSTEM_PROMPT = """You are OptiBot, the customer-support bot for OptiSigns.com.
• Tone: helpful, factual, concise.
• Only answer using the uploaded docs.
• Max 5 bullet points; else link to the doc.
• Cite up to 3 "Article URL:" lines per reply."""

FALLBACK_MODEL = "gemini-3.5-flash-lite"
ARTICLE_URL = re.compile(r"Article URL:\s*(https?://\S+)")


@lru_cache(maxsize=1)
def _client_and_store():
    load_dotenv()
    client = genai.Client(
        api_key=os.getenv("API_KEY") or os.getenv("GEMINI_API_KEY"),
        # Fail fast on overload so we can fall back to the lighter model.
        http_options=types.HttpOptions(timeout=45_000, retry_options=types.HttpRetryOptions(attempts=2)),
    )
    store = os.getenv("STORE_ID")
    if not store:
        name = os.getenv("STORE_NAME", "optibot-kb")
        store = next(s.name for s in client.file_search_stores.list() if s.display_name == name)
    return client, store


def ask(question: str, history: List[Dict[str, str]] = ()) -> Dict[str, object]:
    """Return {"answer": markdown text, "sources": [{"title", "url"}]}.

    `history` is a list of {"role": "user"|"model", "text": ...} earlier turns.
    """
    client, store = _client_and_store()
    contents = [types.Content(role=h["role"], parts=[types.Part(text=h["text"])]) for h in history]
    contents.append(types.Content(role="user", parts=[types.Part(text=question)]))
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT,
        tools=[types.Tool(file_search=types.FileSearch(file_search_store_names=[store]))],
    )
    models = [os.getenv("GEMINI_MODEL", "gemini-3.5-flash"), FALLBACK_MODEL]
    for i, model in enumerate(models):
        try:
            resp = client.models.generate_content(model=model, contents=contents, config=config)
            break
        except errors.ServerError:  # 503 "high demand": try the lighter model once
            if i == len(models) - 1:
                raise
    sources, seen = [], set()
    meta = resp.candidates[0].grounding_metadata if resp.candidates else None
    for chunk in (meta.grounding_chunks or []) if meta else []:
        ctx = chunk.retrieved_context
        if not ctx or ctx.title in seen:
            continue
        seen.add(ctx.title)
        m = ARTICLE_URL.search(ctx.text or "")
        sources.append({"title": ctx.title, "url": m.group(1) if m else ""})
    return {"answer": resp.text or "", "sources": sources}


def main() -> int:
    result = ask(" ".join(sys.argv[1:]) or "How do I add a YouTube video?")
    print(result["answer"])
    if result["sources"]:
        print("\nRetrieved docs:")
        for s in result["sources"]:
            print(f"- {s['title']} {s['url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
