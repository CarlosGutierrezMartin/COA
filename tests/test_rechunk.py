"""A loaded version whose chunks came from an older chunker is re-chunked in place."""
import yaml

from coa.ingest.chunk import CHUNKER_VERSION
from coa.ingest.embed import HashingEmbedder, embed_records
from coa.ingest.load import load_version
from tests.corpus import HERE, fixture_records, load_fixture_corpus


def _count(conn, vid):
    return conn.execute("select count(*) from chunks where version_id = %s", (vid,)).fetchone()[0]


def test_older_chunker_is_replaced_and_current_one_is_skipped(conn, tmp_path):
    versions = load_fixture_corpus(conn, tmp_path, HashingEmbedder())
    vid = versions["fda-core-pros-2024"]
    before = _count(conn, vid)
    passages = yaml.safe_load((HERE / "fixtures" / "corpus.yaml").read_text())["fda-core-pros-2024"][:1]
    records = fixture_records(passages)
    emb = embed_records([r.embed_text for r in records], HashingEmbedder())

    # Without a chunker version (old callers), a loaded version is left alone.
    assert load_version(conn, vid, records, emb).skipped

    res = load_version(conn, vid, records, emb, CHUNKER_VERSION)
    conn.commit()
    assert not res.skipped and res.replaced == before and res.inserted == 1
    assert _count(conn, vid) == 1
    row = conn.execute(
        "select status, chunker_version, superseded_at from document_versions where id = %s", (vid,)
    ).fetchone()
    assert row == ("loaded", CHUNKER_VERSION, None)

    # Same chunker again: nothing to do.
    assert load_version(conn, vid, records, emb, CHUNKER_VERSION).skipped
