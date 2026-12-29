from app.faq_policy import normalize_answer_typography

def test_groq_typography_normalization_is_narrow():
    approved = "Open Orders, select the item. Final-sale items are excluded."
    assert normalize_answer_typography("Open\u202fOrders, select the item. Final\u2011sale items are excluded.") == approved
    assert normalize_answer_typography("Open\u00a0Orders, select the item. Final-sale items are excluded.") == approved
    for altered in (approved.replace("excluded", "included"), approved.replace("Final-sale", "Final−sale"), approved+" Private data.", approved.replace("Open Orders", "Open  Orders")):
        assert normalize_answer_typography(altered) != approved
