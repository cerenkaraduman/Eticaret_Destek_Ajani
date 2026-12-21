"""Politika bilgi tabanı (RAG).

Akış: Markdown dokümanlar -> başlık bazlı chunk'lar -> Ollama embedding ->
FAISS (inner product = cosine, vektörler normalize) -> skor eşiği ile filtre.

Retrieval bir **tool** olarak sunulur (Agentic RAG): agent, soruya göre
politika aramasının gerekip gerekmediğine kendisi karar verir.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Sequence

import faiss
import numpy as np

Embedder = Callable[[Sequence[str]], np.ndarray]

# Qwen3-Embedding, sorgu tarafında görev talimatı ile daha iyi sonuç verir.
QUERY_INSTRUCTION = (
    "Instruct: Bir e-ticaret müşterisinin sorusuna cevap veren politika paragrafını bul\n"
    "Query: "
)


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    source: str
    title: str
    section: str
    text: str

    def as_context(self) -> str:
        return f"{self.title} > {self.section}\n{self.text}"


def chunk_markdown(path: Path) -> list[Chunk]:
    """Dokümanı '## ' başlıklarına göre bölümlere ayırır (başlık bazlı chunking).

    Politika dokümanlarında her bölüm tek bir kuralı anlattığı için başlık bazlı
    bölme, sabit karakter bölmeye göre anlam bütünlüğünü daha iyi korur.
    """
    title, section, buffer, chunks = path.stem, "", [], []

    def flush() -> None:
        text = " ".join(" ".join(buffer).split())
        if section and text:
            chunks.append(Chunk(f"{path.stem}#{len(chunks) + 1}", path.name, title, section, text))

    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
        elif line.startswith("## "):
            flush()
            section, buffer = line[3:].strip(), []
        elif line.strip():
            buffer.append(line.strip())
    flush()
    return chunks


def load_chunks(policies_dir: Path) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in sorted(policies_dir.glob("*.md")):
        chunks.extend(chunk_markdown(path))
    return chunks


def _normalize(vectors: np.ndarray) -> np.ndarray:
    vectors = np.asarray(vectors, dtype="float32")
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors / np.clip(norms, 1e-12, None)


class OllamaEmbedder:
    def __init__(self, model: str, host: str, num_gpu: int | None = None):
        from ollama import Client

        self.model = model
        self.client = Client(host=host)
        self.options = {"num_gpu": num_gpu} if num_gpu is not None else None

    def __call__(self, texts: Sequence[str]) -> np.ndarray:
        response = self.client.embed(model=self.model, input=list(texts), options=self.options)
        return np.asarray(response.embeddings, dtype="float32")


class PolicyKnowledgeBase:
    def __init__(
        self,
        chunks: list[Chunk],
        embedder: Embedder,
        cache_dir: Path | None = None,
        cache_key: str = "",
        min_score: float = 0.35,
    ):
        if not chunks:
            raise ValueError("Politika dokümanı bulunamadı.")
        self.chunks = chunks
        self.embedder = embedder
        self.min_score = min_score
        self.index = self._load_or_build(cache_dir, cache_key)

    def _load_or_build(self, cache_dir: Path | None, cache_key: str) -> faiss.Index:
        digest = hashlib.sha256(
            (cache_key + json.dumps([asdict(c) for c in self.chunks], ensure_ascii=False)).encode()
        ).hexdigest()[:16]
        index_path = cache_dir / f"policies-{digest}.faiss" if cache_dir else None

        if index_path and index_path.exists():
            index = faiss.read_index(str(index_path))
            if index.ntotal == len(self.chunks):
                return index

        vectors = _normalize(self.embedder([c.as_context() for c in self.chunks]))
        index = faiss.IndexFlatIP(vectors.shape[1])
        index.add(vectors)
        if index_path:
            index_path.parent.mkdir(parents=True, exist_ok=True)
            faiss.write_index(index, str(index_path))
        return index

    def search(self, query: str, top_k: int = 3) -> list[dict]:
        vector = _normalize(self.embedder([QUERY_INSTRUCTION + query]))
        scores, ids = self.index.search(vector, min(top_k, len(self.chunks)))
        results = []
        for score, idx in zip(scores[0], ids[0]):
            if idx < 0 or score < self.min_score:
                continue
            chunk = self.chunks[idx]
            results.append({
                "source": f"{chunk.source} > {chunk.section}",
                "score": round(float(score), 3),
                "text": chunk.text,
            })
        return results


def build_knowledge_base(settings) -> PolicyKnowledgeBase:
    embedder = OllamaEmbedder(settings.embed_model, settings.ollama_host, settings.num_gpu)
    return PolicyKnowledgeBase(
        load_chunks(settings.policies_dir),
        embedder,
        cache_dir=settings.cache_dir,
        cache_key=settings.embed_model,
        min_score=settings.rag_min_score,
    )
