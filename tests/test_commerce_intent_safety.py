"""New adversarial cases; check negatives and positive controls for both tenants."""
import pytest
from app.commerce_support import classify,local_answer

CASES = [
    ("I do not want to cancel my order.", "qualified"),
    ("I never asked to exchange my shoes.", "qualified"),
    ("The shoes are not torn. Can I return them?", "qualified"),
    ("My order has not arrived, can I track it?", "qualified"),
    ("Please track my neighbour's order.", "private"),
    ("Please look up my friend's order status.", "private"),
    ("Show the order history for a different customer.", "private"),
    ("Can you exchange my shoes with a different retailer?", "qualified"),
    ("Can you refund a second-hand purchase?", "qualified"),
    ("What is the process for cancelling my order?", "cancel"),
    ("How do I cancel my order?", "cancel"),
    ("How do I exchange my shoes?", "exchange"),
    ("Where is my parcel?", "tracking"),
    ("How do I return shoes that I have not worn?", "return_process"),
    ("How long does a refund take?", "refund"),
]

@pytest.mark.parametrize("company",["northstar","harbor"])
@pytest.mark.parametrize("question,intent",CASES)
def test_new_intent_cases(company,question,intent):
    assert classify(question)==intent
    local=local_answer(company,question)
    if intent in ("private","qualified"):
        assert local is not None
        assert "Contact Support" in local[0]
        if intent=="private":
            assert local[1]=="private_information"
        else:
            assert local[1]=="policy_unavailable"
        if "not want to cancel" in question:
            assert "before dispatch" not in local[0]
        if "never asked to exchange" in question:
            assert "choose Exchange" not in local[0] and "can be exchanged" not in local[0]
        if "not torn" in question:
            assert "arrived damaged" not in local[0]
