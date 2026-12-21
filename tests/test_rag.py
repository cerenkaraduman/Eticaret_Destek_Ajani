from support_agent.config import PROJECT_ROOT
from support_agent.rag import PolicyKnowledgeBase, load_chunks

from .conftest import KeywordEmbedder

POLICIES = PROJECT_ROOT / "data" / "policies"


def test_heading_chunking():
    chunks = load_chunks(POLICIES)
    assert len(chunks) >= 15
    sections = {c.section for c in chunks}
    assert {"İade süresi", "Kargo ücreti", "Garanti süresi"} <= sections
    assert all(c.text and "##" not in c.text for c in chunks)


def test_search_returns_sources_and_respects_threshold():
    kb = PolicyKnowledgeBase(load_chunks(POLICIES), KeywordEmbedder(), min_score=0.5)
    results = kb.search("garanti", top_k=3)
    assert results and "garanti" in results[0]["source"]
    assert kb.search("xyz qwe", top_k=3) == []
