"""Closed, inspectable equivalence rules; never infer meaning from keywords."""

# These whole questions are general public FAQ paraphrases, without private slots.
REVIEWED_PARAPHRASES = {
    "What is the process for returning shoes I have not worn?": "How do I return unworn shoes?",
    "How can I send back shoes that are still unworn?": "How do I return unworn shoes?",
    "Are shoes worn outdoors eligible for a return?": "Can I return shoes worn outside?",
    "I forgot my password. How do I reset it?": "How do I reset my password?",
}


def canonical_question(question: str) -> str:
    return REVIEWED_PARAPHRASES.get(question, question)


def normalize_answer_typography(answer: str) -> str:
    """Normalize only equivalent nonbreaking typography; no text or numbers."""
    return answer.translate(str.maketrans({"\u2011": "-", "\u202f": " ", "\u00a0": " "}))


def public_clarification(question: str) -> str | None:
    """Recognize only complete ambiguous examples, never infer return conditions."""
    wording = " ".join(question.casefold().strip().rstrip("?").split())
    if wording in {"can i return used shoes", "can i return worn shoes", "can i return shoes i have worn"}:
        return (
            "Have the shoes been worn outside, or are they still unworn? "
            "That detail will help me explain the right return policy."
        )
    return None
