import sys
from datetime import date
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from support_agent.db import Database  # noqa: E402
from support_agent.services import StoreService  # noqa: E402

TODAY = date(2026, 1, 15)


@pytest.fixture
def db():
    database = Database(":memory:")
    database.reset(today=TODAY)
    return database


@pytest.fixture
def service(db):
    return StoreService(db, today=lambda: TODAY, retry_delay=0)


class KeywordEmbedder:
    """Ollama'ya ihtiyaç duymayan, testler için kelime-çantası embedder'ı."""

    VOCAB = ["iade", "kargo", "garanti", "taksit", "fatura", "para", "gun", "ucret", "kart", "hijyen"]

    def __call__(self, texts):
        from support_agent.services import normalize

        vectors = []
        for text in texts:
            t = normalize(text.split("Query: ")[-1])
            counts = [float(t.count(word)) for word in self.VOCAB]
            # Sözlükte hiçbir kelime yoksa, belgelere dik ayrı bir boyut kullan.
            vectors.append(counts + [0.0 if any(counts) else 1.0])
        return np.asarray(vectors, dtype="float32")
