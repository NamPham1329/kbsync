from types import SimpleNamespace

from kb.scraper import Article
from kb.uploader import CHUNK_OVERLAP_TOKENS, MAX_CHUNK_TOKENS, RemoteFile, FileSearchSync, estimate_chunks, plan_delta


def art(i, text):
    return Article(id=i, title=f"A{i}", url=f"https://x/{i}", slug=f"{i}-a", updated_at="", markdown=text)


def test_plan_delta_classifies_new_changed_same_removed():
    a1, a2, a3 = art(1, "same"), art(2, "changed v2"), art(3, "brand new")
    remote = [
        RemoteFile("f1", "1", a1.hash),
        RemoteFile("f2", "2", art(2, "old v1").hash),
        RemoteFile("f9", "9", "deadbeef"),  # article deleted upstream
    ]
    d = plan_delta([a1, a2, a3], remote)
    assert [a.id for a in d.added] == [3]
    assert [(a.id, old) for a, old in d.updated] == [(2, ["f2"])]
    assert [a.id for a in d.skipped] == [1]
    assert d.removed == ["f9"]


def test_plan_delta_no_prune_on_partial_scrape():
    d = plan_delta([art(1, "x")], [RemoteFile("f9", "9", "h")], prune=False)
    assert d.removed == []


def test_duplicate_remote_copies_are_cleaned_up():
    a = art(1, "x")
    d = plan_delta([a], [RemoteFile("f1", "1", a.hash), RemoteFile("f2", "1", "stale")])
    assert d.skipped == [a] and d.removed == ["f2"]


class FakeGenAI:
    """Minimal in-memory stand-in for the parts of the google-genai client we use."""

    def __init__(self):
        self.docs = {}  # doc name -> metadata dict
        self.uploads = 0
        outer = self

        class Documents:
            def list(self, parent):
                return [SimpleNamespace(name=k, state="DocumentState.STATE_ACTIVE",
                                        custom_metadata=[SimpleNamespace(key=mk, string_value=mv, numeric_value=None)
                                                         for mk, mv in v.items()])
                        for k, v in outer.docs.items()]

            def delete(self, name, config):
                outer.docs.pop(name, None)

        class Stores:
            documents = Documents()

            def list(self):
                return []

            def create(self, config):
                return SimpleNamespace(name="fileSearchStores/test")

            def upload_to_file_search_store(self, file_search_store_name, file, config):
                outer.uploads += 1
                outer.docs[f"doc-{outer.uploads}"] = {m["key"]: m["string_value"] for m in config["custom_metadata"]}
                return SimpleNamespace(done=True, error=None)

        self.file_search_stores = Stores()
        self.operations = SimpleNamespace(get=lambda op: op)


def test_second_run_skips_everything_and_update_replaces():
    client = FakeGenAI()
    sync = FileSearchSync(client)
    first = sync.sync([art(1, "a"), art(2, "b")])
    assert (first["added"], first["skipped"]) == (2, 0)

    second = sync.sync([art(1, "a"), art(2, "b")])
    assert (second["added"], second["updated"], second["skipped"], second["files_embedded"]) == (0, 0, 2, 0)

    third = sync.sync([art(1, "a"), art(2, "b2")])
    assert (third["updated"], third["skipped"]) == (1, 1)
    assert len(client.docs) == 2  # old version of article 2 was deleted


def test_estimate_chunks_matches_static_strategy():
    class Enc:
        def encode(self, text):
            return text.split()

    step = MAX_CHUNK_TOKENS - CHUNK_OVERLAP_TOKENS
    assert estimate_chunks("w " * 10, Enc()) == 1
    assert estimate_chunks("w " * MAX_CHUNK_TOKENS, Enc()) == 1
    assert estimate_chunks("w " * (MAX_CHUNK_TOKENS + 1), Enc()) == 2
    assert estimate_chunks("w " * (MAX_CHUNK_TOKENS + step + 1), Enc()) == 3
