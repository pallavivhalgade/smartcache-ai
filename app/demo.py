"""Explicit offline demonstration providers, never presented as real AI output."""

from app.config import load_settings, load_semantic_settings
from app.faq_policy import canonical_question
from app.llm import build_instructions, load_faq


class DemoProvider:
    def __init__(self):
        self.settings = load_settings()
        self.instructions = build_instructions(load_faq())

    async def generate_answer(self, question):
        from app.exact_cache import public_answers
        return public_answers(load_faq()).get(
            canonical_question(question.strip()), "This public FAQ cannot answer that request.")


class DemoEmbeddingProvider:
    async def embed(self, question):
        from app.embeddings import QuestionEmbedding
        settings = load_semantic_settings()
        topics = ["How do I return unworn shoes?", "Can I return shoes worn outside?", "How do I reset my password?"]
        vector = [0.0] * settings.dimensions
        vector[topics.index(canonical_question(question.strip())) % settings.dimensions] = 1.0
        return QuestionEmbedding(tuple(vector), settings.embedding_model, settings.dimensions,
                                 version="offline-demo-v1")
