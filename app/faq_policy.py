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


def _normalize_question(question: str) -> str:
    return " ".join(question.casefold().strip().rstrip("?!.").split())


# A shared grammar for how/eligibility questions. Whole-question matching keeps
# extra instructions, private order details and unsupported conditions out.
_RETURN_VERB = (
    r"(?:(?:can|could|may) (?:i|we) (?:still )?|"
    r"how (?:do|can|could|should) (?:i|we) |how to |"
    r"is it possible to |i (?:want|need|would like) to )(?:return|send back)"
)
_SHOES = r"(?:my |the |these |a pair of )?shoes"
_WORN_CONDITION = r"(?:worn|used|tried on)"
_AMBIGUOUS_WORN = re.compile(
    rf"(?:{_RETURN_VERB} (?:my |the |these )?{_WORN_CONDITION} shoes(?: once)?|"
    rf"{_RETURN_VERB} {_SHOES} (?:i (?:have )?(?:worn|used|tried on)|(?:worn|used|tried on)(?: once| indoors| inside)?)|"
    r"are (?:worn|used|tried on) shoes (?:returnable|eligible for (?:a )?return)|"
    r"(?:can|could|may) (?:worn|used|tried on) shoes be returned|"
    r"i (?:have )?(?:wore|worn|used|tried on) (?:my |the |these )?shoes(?: once| indoors| inside)?[.,]? (?:can|could|may) i (?:still )?return them)"
)


def public_clarification(question: str) -> str | None:
    """Explain the known unworn-only policy without inventing indoor eligibility."""
    if _AMBIGUOUS_WORN.fullmatch(_normalize_question(question)):
        return (
            "The standard return policy covers unworn shoes only. Shoes worn outside are not eligible. "
            "Have they been worn outside, or are they still unworn? "
            "If you only tried them on indoors, this sample policy does not specify whether they can be returned."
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
    rf"(?:{_RETURN_VERB} {_SHOES} (?:worn|i wore|i have worn|used) (?:outside|outdoors)|"
    rf"{_RETURN_VERB} (?:my |the |these )?shoes (?:that )?(?:have been |were )?worn (?:outside|outdoors)|"
    r"are shoes worn (?:outside|outdoors) (?:returnable|eligible for (?:a )?return)|"
    r"(?:can|could|may) shoes worn (?:outside|outdoors) be returned|"
    r"i (?:wore|have worn) (?:my |the |these )?shoes (?:outside|outdoors)[.,]? (?:can|could|may) i (?:still )?return them)"
)
_FINAL_SALE = re.compile(
    r"(?:can|could|may) i return (?:my |the )?(?:unworn )?final[- ]sale shoes"
)


def return_policy_answer(question: str, *, days: int) -> str | None:
    """Answer supported policy variations conservatively, without LLM or cache.

    Only the complete question can match. Unknown conditions, customer IDs,
    instructions, or extra clauses are deliberately not interpreted.
    """
    wording = _normalize_question(question)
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
