from kb.markdown import build_document, html_to_markdown, slugify

HTML = """
<h2 id="h_1"><span style="color:#434343">Getting <strong>Started</strong></span></h2>
<p><a name="Needed"></a></p>
<p>See <a href="#Needed">below</a>, <a href="/hc/en-us/articles/1">a relative link</a>
and <a href="https://support.optisigns.com/hc/en-us/articles/2">another article</a>.</p>
<pre class="wysiwyg-code-block"><code class="language-auto">curl -s https://x.sh | sh
echo done</code></pre>
<p><iframe src="//www.youtube-nocookie.com/embed/GyWZd10ure0" width="560"></iframe></p>
<figure class="wysiwyg-table"><table><tbody>
<tr><td><p><strong>NOTE</strong></p></td></tr><tr><td>Files in Trash count toward storage.</td></tr>
</tbody></table></figure>
<table><tr><th>Device</th><th>Path</th></tr><tr><td>USB</td><td>/media/usb</td></tr></table>
<script>track()</script>
"""


def md():
    return html_to_markdown(HTML)


def test_headings_are_atx_and_clean():
    assert "## Getting **Started**" in md() or "## Getting Started" in md()


def test_links_preserved_relative_and_anchor():
    out = md()
    assert "[below](#Needed)" in out
    assert "[a relative link](/hc/en-us/articles/1)" in out
    assert "(https://support.optisigns.com/hc/en-us/articles/2)" in out


def test_code_block_fenced_verbatim():
    assert "```\ncurl -s https://x.sh | sh\necho done\n```" in md()


def test_youtube_iframe_becomes_link():
    assert "https://www.youtube.com/watch?v=GyWZd10ure0" in md()


def test_callout_table_becomes_blockquote_and_data_table_kept():
    out = md()
    assert "> **NOTE**" in out
    assert "| Device | Path |" in out and "| USB | /media/usb |" in out


def test_noise_removed():
    out = md()
    assert "track()" not in out and "style" not in out and "<" not in out.replace("<br>", "")


def test_slugify_keeps_id_prefix():
    url = "https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns"
    assert slugify(url) == "360051014713-how-to-use-youtube-with-optisigns"


def test_document_has_article_url_for_citations():
    doc = build_document({"title": "T", "html_url": "https://s/hc/a/1-t", "body": "<p>x</p>"})
    assert doc.startswith("# T\n\nArticle URL: https://s/hc/a/1-t\n")
    assert doc.rstrip().endswith("Article URL: https://s/hc/a/1-t")
