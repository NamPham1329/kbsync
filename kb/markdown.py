"""Convert Zendesk article HTML into clean, RAG-friendly Markdown."""
from __future__ import annotations

import hashlib
import re
from urllib.parse import unquote, urlparse

from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from markdownify import MarkdownConverter

# Attributes worth keeping; everything else (style, data-*, id, width...) is noise.
KEEP_ATTRS = {"href", "src", "alt", "title", "colspan", "rowspan"}
YOUTUBE_EMBED = re.compile(r"(?:youtube(?:-nocookie)?\.com/embed/)([\w-]{6,})")


def slugify(html_url: str) -> str:
    """`.../articles/123-How-to-Foo` -> `123-how-to-foo` (id prefix keeps names unique)."""
    tail = unquote(urlparse(html_url).path.rstrip("/").split("/")[-1]).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", tail).strip("-")
    return slug or "article"


def _absolute(src: str) -> str:
    return "https:" + src if src.startswith("//") else src


def _media_link(soup: BeautifulSoup, label: str, url: str) -> Tag:
    p = soup.new_tag("p")
    a = soup.new_tag("a", href=url)
    a.string = label
    p.append(a)
    return p


def clean_html(html: str) -> BeautifulSoup:
    """Strip presentation noise so markdownify only sees semantic structure."""
    soup = BeautifulSoup(html or "", "html.parser")

    for node in soup.find_all(string=lambda s: isinstance(s, Comment)):
        node.extract()
    for tag in soup.find_all(["script", "style", "noscript", "button", "form", "nav"]):
        tag.decompose()

    # Embedded media -> plain links (markdownify drops iframes/videos entirely).
    for iframe in soup.find_all("iframe"):
        src = _absolute(iframe.get("src", ""))
        m = YOUTUBE_EMBED.search(src)
        if m:
            iframe.replace_with(_media_link(soup, "Watch video on YouTube", f"https://www.youtube.com/watch?v={m.group(1)}"))
        elif src:
            iframe.replace_with(_media_link(soup, iframe.get("title") or "Embedded content", src))
        else:
            iframe.decompose()
    for video in soup.find_all("video"):
        src = video.get("src") or (video.find("source") or {}).get("src", "")
        if src:
            video.replace_with(_media_link(soup, f"Video: {video.get('title') or 'demo'}", _absolute(src)))
        else:
            video.decompose()

    # Empty anchor targets (<a name="x"></a>) and href-less links carry no content.
    for a in soup.find_all("a"):
        if a.parent is not None and not a.get("href"):
            if a.get_text(strip=True):
                a.unwrap()
            else:
                a.decompose()

    # Inline wrappers used only for colour/underline.
    for tag in soup.find_all(["span", "font", "u", "figure", "colgroup", "col"]):
        if tag.parent is None:  # already removed with an ancestor
            continue
        if tag.name in ("colgroup", "col"):
            tag.decompose()
        else:
            tag.unwrap()

    # Single-column tables are callout boxes ("NOTE" / "TIP") -> blockquotes.
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if rows and all(len(r.find_all(["td", "th"], recursive=False)) <= 1 for r in rows):
            quote = soup.new_tag("blockquote")
            for r in rows:
                cell = r.find(["td", "th"])
                if cell and cell.get_text(strip=True):
                    p = soup.new_tag("p")
                    for child in list(cell.contents):
                        p.append(child)
                    quote.append(p)
            table.replace_with(quote)

    for tag in soup.find_all(True):
        lang = None
        if tag.name == "code":
            for cls in tag.get("class", []):
                if cls.startswith("language-") and cls != "language-auto":
                    lang = cls[len("language-"):]
        tag.attrs = {k: v for k, v in tag.attrs.items() if k in KEEP_ATTRS}
        if lang:
            tag["data-lang"] = lang
        if tag.name == "img" and tag.get("src"):
            tag["src"] = _absolute(tag["src"])

    # Drop paragraphs that became empty (e.g. after removing anchors).
    for p in soup.find_all(["p", "div"]):
        if p.parent is not None and not p.get_text(strip=True) and not p.find(["img", "a", "br", "hr"]):
            p.decompose()
    return soup


class _Converter(MarkdownConverter):
    def convert_pre(self, el, text, parent_tags):
        code = el.find("code")
        lang = code.get("data-lang", "") if code else ""
        body = el.get_text().strip("\n")
        return f"\n\n```{lang}\n{body}\n```\n\n"


def html_to_markdown(html: str) -> str:
    soup = clean_html(html)
    md = _Converter(
        heading_style="ATX",
        bullets="-",
        escape_underscores=False,
        escape_asterisks=False,
        table_infer_header=True,
    ).convert_soup(soup)
    md = md.replace(" ", " ")
    md = re.sub(r"[ \t]+\n", "\n", md)          # trailing whitespace
    md = re.sub(r"\n{3,}", "\n\n", md)           # blank-line runs
    md = re.sub(r"^(#{1,6})\s+\*\*(.+?)\*\*\s*$", r"\1 \2", md, flags=re.M)  # bold inside headings
    return md.strip() + "\n"


def build_document(article: dict) -> str:
    """Full Markdown file: title, citation line, body, citation line again.

    The `Article URL:` line is repeated at the end so that chunks from the end of
    long articles still carry a citable URL.
    """
    url = article["html_url"]
    title = (article.get("title") or "").strip()
    body = html_to_markdown(article.get("body") or "")
    return (
        f"# {title}\n\n"
        f"Article URL: {url}\n\n"
        f"{body}\n"
        f"---\n"
        f"Article URL: {url}\n"
    )


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
