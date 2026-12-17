"""Tests with the real models (bge-m3, bge-reranker-v2-m3, Docling).

They download several GB from Hugging Face, so they only run when COA_RUN_ML=1
(the `ml` CI job and Colab). Everything else is covered without models.
"""
import os

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("COA_RUN_ML") != "1", reason="set COA_RUN_ML=1 to run")


@pytest.fixture(scope="module")
def bge():
    from coa.ingest.embed import BgeM3Embedder

    return BgeM3Embedder()


def test_spanish_paraphrase_retrieves_english_passage(conn, tmp_path, bge):
    from coa.search.hybrid import hybrid_search
    from tests.corpus import load_fixture_corpus

    load_fixture_corpus(conn, tmp_path, bge)
    hits = hybrid_search(conn, "¿Con qué frecuencia hay que medir los efectos secundarios?", bge, match_count=8)
    assert any("schedule of assessments" in h.text for h in hits), [h.text[:60] for h in hits]
    hits = hybrid_search(conn, "¿Recomienda la EMA algún cuestionario concreto?", bge, match_count=8)
    assert any("does not recommend any specific questionnaire" in h.text for h in hits)


def test_bge_m3_vectors_are_1024_and_normalised(bge):
    import numpy as np

    v = bge.embed(["physical function", "función física"])
    assert v.shape == (2, 1024)
    assert np.allclose(np.linalg.norm(v, axis=1), 1, atol=1e-4)
    assert float(v[0] @ v[1]) > 0.6


def test_reranker_puts_relevant_passage_first():
    from coa.search.rerank import BgeReranker

    r = BgeReranker()
    scores = r.score(
        "How often should side effects be assessed?",
        ["Missing questionnaires are frequent in oncology.",
         "The schedule of assessments should capture the onset and duration of side effects."],
    )
    assert scores[1] > scores[0]


def test_docling_parses_pdf_with_sections_and_pages(tmp_path):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    from coa.ingest.chunk import chunk_document, embedding_tokenizer
    from coa.ingest.parse import parse

    pdf = tmp_path / "doc.pdf"
    c = canvas.Canvas(str(pdf), pagesize=letter)
    for page in range(1, 4):
        c.setFont("Helvetica-Bold", 16)
        c.drawString(72, 720, f"{page}. Section {page}")
        c.setFont("Helvetica", 11)
        for line in range(10):
            c.drawString(72, 690 - 14 * line, f"Patient-reported outcome text on page {page}, line {line}.")
        c.showPage()
    c.save()
    result = parse(pdf, tmp_path / "cache")
    assert result.page_count == 3 and result.coverage == 1.0
    chunks = chunk_document(result.document, embedding_tokenizer(512))
    assert chunks and all(ch.section_path and ch.page >= 1 for ch in chunks)


def test_reranker_cpu_latency_is_measured():
    """Measures reranking 40 candidates of ~400 tokens; written to the CI job summary."""
    import statistics
    import time

    from coa.search.rerank import BgeReranker

    r = BgeReranker(device="cpu")
    passage = ("Patient-reported outcome measures capture symptoms and physical function " * 40).strip()
    texts = [f"{i} {passage}" for i in range(40)]
    r.score("warm up", texts[:2])
    runs = []
    for _ in range(3):
        t0 = time.perf_counter()
        r.score("How often should side effects be assessed?", texts)
        runs.append(time.perf_counter() - t0)
    line = (f"Reranker CPU latency, 40 candidates x ~400 tokens: median {statistics.median(runs):.2f} s "
            f"(runs: {', '.join(f'{x:.2f}' for x in runs)}; {os.cpu_count()} CPUs)")
    print(line)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"- {line}\n")
