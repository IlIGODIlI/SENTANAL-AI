"""Rules and helpers that need no network."""
import pytest

from app.ml.risk_engine import risk_engine
from app.rag.chunker import TextChunker
from app.rag.loader import DocumentLoader
from app.rag.metadata_manager import metadata_manager
from app.services.confidence_service import confidence_service
from app.services.similarity_service import similarity_service


def test_chunks_overlap_and_lose_nothing():
    text = "".join(chr(97 + n % 26) for n in range(1200))
    chunks = TextChunker(chunk_size=500, overlap=100).split(text)
    assert chunks[0][-100:] == chunks[1][:100]
    assert chunks[0] + "".join(chunk[100:] for chunk in chunks[1:]) == text


def test_an_overlap_as_large_as_the_chunk_is_refused():
    with pytest.raises(ValueError):
        TextChunker(chunk_size=100, overlap=100)


@pytest.mark.parametrize("score,level", [(95, "Very High"), (75, "High"), (60, "Medium"), (59.9, "Low")])
def test_confidence_levels(score, level):
    assert confidence_service.generate(score)["confidence_level"] == level


def test_risk_score_counts_each_factor():
    calm = {"property_value": 10, "weapon_used": "No", "time": "12:00", "arrest_made": "Yes"}
    severe = {"property_value": 2_000_000, "weapon_used": "Yes", "time": "23:30", "arrest_made": "No"}
    assert risk_engine.calculate(calm) == {"risk_score": 0, "reasons": []}
    assert risk_engine.calculate(severe)["risk_score"] == 85


def test_cosine_similarity():
    assert similarity_service.cosine_similarity([1, 0], [2, 0]) == pytest.approx(1)
    assert similarity_service.cosine_similarity([1, 0], [0, 1]) == 0
    assert similarity_service.cosine_similarity([0, 0], [1, 1]) == 0


def test_documents_keep_their_source():
    documents = metadata_manager.create_metadata(["one", "two"], "case.pdf")
    assert len(documents) == 2 and "case.pdf" in str(documents[0])


def test_text_loader_reads_the_sample_case():
    assert DocumentLoader().load_text("data/raw/sample_case.txt").strip()
