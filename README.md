# kbsync — Help Center → Vector Store daily sync

Scrapes every published article from the OptiSigns Help Center, normalizes it to Markdown, and keeps a
Google Gemini **File Search store** in sync for the OptiBot assistant. Each run uploads only new/changed articles.

## Setup

```bash
cp .env.sample .env          # put your Gemini key (aistudio.google.com/apikey) in API_KEY
python3.12 -m venv .venv && . .venv/bin/activate     # Python 3.10+ (google-genai requirement)
pip install -r requirements-dev.txt
```

## Run locally

```bash
python main.py --scrape-only        # Markdown only -> ./articles/<id>-<slug>.md
python main.py                      # scrape + delta upload to File Search store "optibot-kb"
python ask.py "How do I add a YouTube video?"   # CLI sanity check (Gemini + File Search tool)
python chat.py                      # local chat UI on http://localhost:8000
pytest -q                           # tests for HTML->MD and delta logic
```

Docker (runs once, exits 0):

```bash
docker build -t kbsync .
docker run --rm -e API_KEY=<gemini-key> kbsync main.py
docker run --rm -p 8000:8000 -e HOST=0.0.0.0 --env-file .env kbsync chat.py   # chat UI
```

## How it works

- **Scrape** — public Zendesk Help Center API (`/api/v2/help_center/en-us/articles.json`, paginated), drafts skipped.
  The API returns only the article body, so site nav, headers, footers and ads never enter the pipeline.
- **Clean** — BeautifulSoup strips inline styles, `data-*`/ids, colour spans, empty anchor targets and scripts;
  YouTube iframes/videos become links; one-column "NOTE/TIP" tables become blockquotes; real tables stay as Markdown
  tables. markdownify then emits ATX headings, fenced code blocks and links exactly as written (relative and `#anchor`
  links are kept). Each file starts with `# Title` and an `Article URL: …` line (repeated at the end) so the
  assistant can cite it.
- **Upload** — `file_search_stores.upload_to_file_search_store` (API only), polling each operation until embedded.
- **Chunking** — fixed-size `white_space_config`, **500 tokens with 100 overlap** (Gemini's max is 512). The median
  article is ~1.3k tokens, so it becomes ~3 chunks of roughly one how-to section each; the overlap keeps numbered
  steps together across a boundary, and small chunks keep retrieval precise.
  The API does not report chunk counts, so the job computes them with tiktoken using the same size/overlap and logs them.
- **Delta** — each store document carries `custom_metadata` `article_id`, `content_hash` (SHA-256 of the Markdown)
  and `updated_at`. A run lists the store, then: new id → **added**; hash changed → **updated** (new document
  embedded, old one deleted); same hash → **skipped**; gone upstream → **removed**. State lives in the
  store itself, so the container needs no disk or database. If an embed fails, old versions are kept and the
  run exits non-zero; the next run self-heals.

Each run ends with a line like
`Run summary: added=0 updated=2 skipped=397 removed=0 files_embedded=2 chunks_embedded=5`.

## Daily job & logs

Runs on **GitHub Actions** ([`.github/workflows/daily-sync.yml`](.github/workflows/daily-sync.yml)): every day at
02:00 UTC (plus a manual "Run workflow" button) it runs the tests, builds the Docker image and runs `main.py` with
the `GEMINI_API_KEY` repository secret. Each run shows the `added/updated/skipped` summary on its page and keeps the
full log as an artefact for 30 days. A concurrency group prevents overlapping runs.

Job logs: _<link to the Actions page, e.g. https://github.com/USER/REPO/actions/workflows/daily-sync.yml>_

## Assistant screenshot

AI Studio's chat UI has no way to pick an API-created File Search store, so `chat.py` serves a minimal page that calls the same
store with the verbatim OptiBot system prompt and shows the retrieved article URLs:

![OptiBot answering "How do I add a YouTube video?" with citation](docs/chat-youtube.jpg)
