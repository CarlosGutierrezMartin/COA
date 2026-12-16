"""Load the synthetic fixture corpus into $COA_DATABASE_URL (used by CI before `coa qc`)."""
import tempfile
from pathlib import Path

from coa.db import connect
from coa.ingest.embed import HashingEmbedder
from tests.corpus import load_fixture_corpus

if __name__ == "__main__":
    with connect() as conn:
        versions = load_fixture_corpus(conn, Path(tempfile.mkdtemp()), HashingEmbedder())
    print(f"loaded fixture corpus: {versions}")
