"""Closed, inspectable equivalence and public policy interpretation rules."""

import re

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

# Whole-question patterns, not a similarity or keyword-only classifier. These
# answers are derived solely from public policy facts, never stored as cache hits.
_RETURN_WINDOW = re.compile(
    r"(?:can|could|may) (?:i|we) (?:still )?return (?:my |the |these )?"
    r"(?:unworn |unused |standard )?shoes (after|within|on day|at) "
    r"([0-9]{1,3})(?: days?)?(?: (?:of|from|since|after) delivery)?"
)
_GENERAL_RETURN = re.compile(
    r"(?:what(?: is|'s) (?:your|the) (?:shoe )?return policy|"
    r"how (?:long|many days) (?:do i have|can i wait) to return (?:my |the )?shoes|"
    r"how do i return (?:my |the )?(?:unworn |unused )?shoes|"
    r"(?:can|could|may) i return (?:my |the )?(?:unworn|unused) shoes)"
)
_WORN_OUTSIDE = re.compile(
    r"(?:can|could|may) i return (?:my |the )?shoes (?:worn|i wore|i have worn) (?:outside|outdoors)"
)
_FINAL_SALE = re.compile(
    r"(?:can|could|may) i return (?:my |the )?(?:unworn )?final[- ]sale shoes"
)


def return_policy_answer(question: str, *, days: int) -> str | None:
    """Answer supported policy variations conservatively, without LLM or cache.

    Only the complete question can match. Unknown conditions, customer IDs,
    instructions, or extra clauses are deliberately not interpreted.
    """
    wording = " ".join(question.casefold().strip().rstrip("?!.").split())
    policy = (
        f"Unworn standard shoes can be returned within {days} days of delivery. "
        "Final-sale items are excluded."
    )
    if _GENERAL_RETURN.fullmatch(wording):
        return policy
    if _WORN_OUTSIDE.fullmatch(wording):
        return "No. Shoes worn outside are not eligible under this demonstration return policy."
    if _FINAL_SALE.fullmatch(wording):
        return "No. Final-sale items are excluded from this demonstration return policy."
    match = _RETURN_WINDOW.fullmatch(wording)
    if not match:
        return None
    relation, number = match.groups()
    elapsed = int(number)
    # 'After 14 days' is not the same as 'on day 14'.
    if (relation == "after" and elapsed >= days) or (relation in ("on day", "at") and elapsed > days):
        return f"No. The return window is {days} days from delivery. {policy}"
    if relation == "within" and elapsed > days:
        return f"Only if the return is within the first {days} days of delivery. {policy}"
    if relation == "after":
        return f"Only if the return is still within {days} days of delivery. {policy}"
    return f"Yes, provided the shoes meet the policy conditions. {policy}"
