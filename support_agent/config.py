"""Uygulama ayarları.

Tüm ayarlar `.env` dosyasından (yoksa ortam değişkenlerinden) okunur. Kodda sabit
yazılmış adres, model adı veya gizli bilgi bulunmaz.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def _env(name: str, default: str) -> str:
    value = os.getenv(name, "").strip()
    return value or default


@dataclass(frozen=True)
class Settings:
    ollama_host: str
    chat_model: str
    embed_model: str
    num_ctx: int
    num_gpu: int | None
    num_predict: int
    db_path: Path
    policies_dir: Path
    cache_dir: Path
    rag_top_k: int
    rag_min_score: float
    max_input_chars: int
    max_model_calls: int
    max_tool_calls: int


def load_settings() -> Settings:
    return Settings(
        ollama_host=_env("OLLAMA_HOST", "http://localhost:11434"),
        chat_model=_env("CHAT_MODEL", "qwen3:4b-instruct-2507-q4_K_M"),
        embed_model=_env("EMBED_MODEL", "qwen3-embedding:0.6b"),
        num_ctx=int(_env("NUM_CTX", "8192")),
        # Boş: Ollama GPU'yu kendisi seçer. 0: yalnızca CPU (eski/uyumsuz GPU'larda).
        num_gpu=int(_env("NUM_GPU", "-1")) if _env("NUM_GPU", "") else None,
        num_predict=int(_env("NUM_PREDICT", "512")),
        db_path=PROJECT_ROOT / _env("DB_PATH", "data/store.db"),
        policies_dir=PROJECT_ROOT / "data" / "policies",
        cache_dir=PROJECT_ROOT / ".cache",
        rag_top_k=int(_env("RAG_TOP_K", "3")),
        rag_min_score=float(_env("RAG_MIN_SCORE", "0.35")),
        max_input_chars=int(_env("MAX_INPUT_CHARS", "1000")),
        max_model_calls=int(_env("MAX_MODEL_CALLS", "8")),
        max_tool_calls=int(_env("MAX_TOOL_CALLS", "8")),
    )


settings = load_settings()
