"""Pinned real MiniLM vectors for the closed public FAQ; no network inference."""
import json
import os
from functools import lru_cache
from pathlib import Path

from app.config import load_semantic_settings
from app.embeddings import EmbeddingError, QuestionEmbedding
from app.local_embeddings import VERSION

@lru_cache(maxsize=1)
def load_vectors():
    from app.exact_cache import PUBLIC_QUESTIONS
    from app.faq_policy import REVIEWED_PARAPHRASES
    data = json.loads((Path(__file__).parent / "data" / "public_minilm_vectors.json").read_text())
    if data["version"] != VERSION or set(data["vectors"]) != PUBLIC_QUESTIONS | set(REVIEWED_PARAPHRASES):
        raise ValueError("Public vector fixture does not match policy")
    return {q: QuestionEmbedding(tuple(v), "all-MiniLM-L6-v2-onnx-avx2", 384, VERSION)
            for q, v in data["vectors"].items()}

def public_semantic_enabled():
    if os.getenv("PUBLIC_SEMANTIC_ENABLED", "false").lower() != "true":
        return False
    try:
        settings = load_semantic_settings()
        return settings.enabled and settings.embedding_provider == "local_minilm" and bool(load_vectors())
    except (ValueError, OSError, KeyError, TypeError, EmbeddingError):
        return False

def public_embedding(question):
    if not public_semantic_enabled():
        raise EmbeddingError("public_embedding_disabled")
    try:
        return load_vectors()[question.strip()]
    except KeyError:
        raise EmbeddingError("public_embedding_not_reviewed") from None
