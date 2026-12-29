from unittest.mock import AsyncMock
import math
import pytest
from app.public_embeddings import public_embedding, public_semantic_enabled, load_vectors
from app.embeddings import EmbeddingError
from app.faq_policy import REVIEWED_PARAPHRASES

def test_public_fixture_is_closed_and_real(monkeypatch):
    monkeypatch.setenv("PUBLIC_SEMANTIC_ENABLED", "true")
    monkeypatch.setenv("SEMANTIC_CACHE_ENABLED", "true")
    monkeypatch.setenv("SEMANTIC_EMBEDDING_PROVIDER", "local_minilm")
    assert public_semantic_enabled()
    for phrasing, canonical in REVIEWED_PARAPHRASES.items():
        a,b=public_embedding(phrasing),public_embedding(canonical)
        assert a.dimensions == 384 and a.version == b.version
        assert .70 <= sum(x*y for x,y in zip(a.vector,b.vector)) < 1.0
        assert math.isclose(math.hypot(*a.vector),1.0,rel_tol=1e-5)
    with pytest.raises(EmbeddingError):
        public_embedding("My personal account number is 12345")
    monkeypatch.setenv("PUBLIC_SEMANTIC_ENABLED", "false")
    assert not public_semantic_enabled()
