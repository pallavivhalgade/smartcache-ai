"""Grounded public retail support; cache only validated, equivalent guidance."""
from dataclasses import dataclass
from datetime import datetime, timezone
import asyncio
import hashlib
import json
import re
from time import perf_counter
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select, func
from sqlalchemy.exc import SQLAlchemyError

from app.config import load_cache_settings
from app.database import session_scope
from app.exact_cache import ExactCache
from app.faq_policy import return_policy_answer, public_clarification
from app.llm import GroqProvider, LLMError
from app.models import CacheEntry
from app.schemas import AnswerResponse

SUPPORT = ("Open Help > Contact Support in the retailer's storefront for a representative. "
           "This is a fictional demo; no real phone number or ticket service is connected. "
           "Do not submit personal order or payment details here.")
COMPANIES = {
    "northstar": {"name": "Northstar Gear", "days": 30, "damage_days": 7, "refund": "5–7", "shipping": "3–5"},
    "harbor": {"name": "Harbor Outfitters", "days": 14, "damage_days": 3, "refund": "7–10", "shipping": "4–7"},
}

def facts_for(company):
    p = COMPANIES[company]
    days = p["days"]
    return {
        "return_window": f"Unworn standard shoes can be returned within {days} days of delivery; final-sale items are excluded.",
        "return_steps": "Open Orders, select the item, and choose Return. Follow the instructions for packing and sending it back.",
        "exchange_window": f"Unworn standard shoes can be exchanged within {days} days of delivery, subject to stock. Final-sale items are excluded.",
        "exchange_steps": "Open Orders, select the item, and choose Exchange. Select the replacement size; if it is unavailable, contact support.",
        "wrong_size": "If you received a different shoe size from the one you ordered, report the fulfillment error to support rather than treating it as an ordinary return. If you ordered the wrong size yourself, the standard exchange policy applies. Keep the item and packaging and include photos through the retailer's secure support channel.",
        "wrong_item": "If the delivered item differs from what you ordered, contact support to report the fulfillment error. Keep the packaging and item until support provides instructions.",
        "damage": f"If your shoes arrived damaged or defective, report the issue within {p['damage_days']} days of delivery. Keep the item and packaging and share photos through the retailer's secure support channel.",
        "refund": f"After the return is received and approved, refunds are issued to the original payment method within {p['refund']} business days. Bank processing may take longer.",
        "shipping": f"Standard shipping is estimated at {p['shipping']} business days after dispatch. Delivery dates are estimates, not guarantees.",
        "tracking": "Open Orders and select Track shipment to view the carrier's latest tracking update. This demo cannot access a personal order.",
        "cancel": "You can request cancellation from Orders before dispatch. After dispatch, use the return process if the item is eligible.",
        "password": "Select Forgot password on the sign-in page and follow the email instructions. Never share your password here.",
        "support": SUPPORT,
        "worn": "Shoes worn outside are not eligible for standard returns or exchanges. If the shoes were only tried indoors, eligibility is not specified; contact support.",
        "final_sale": "Final-sale items are excluded from standard returns and exchanges. If an item arrived damaged or incorrect, contact support to report the issue.",
        "payment": "This sample does not list accepted payment methods or payment fees. Check the retailer's checkout page or contact support.",
    }

# Typed intents permit safe reuse only when the whole recognized issue is equivalent.
# The generator receives an intent and approved facts, never the untrusted raw input.
WORKFLOWS = {
    "wrong_size": ("wrong_size", "exchange_window", "exchange_steps", "support"),
    "wrong_item": ("wrong_item", "support"),
    "damaged": ("damage", "support"),
    "exchange": ("exchange_window", "exchange_steps"),
    "return_process": ("return_window", "return_steps"),
    "tracking": ("tracking", "support"),
    "cancel": ("cancel", "return_window"),
}
STATIC = {
    "return_window": ("return_window",), "exchange_window": ("exchange_window",),
    "refund": ("refund",), "shipping": ("shipping",), "password": ("password",),
    "support": ("support",), "worn": ("worn", "support"),
    "final_sale": ("final_sale",), "payment": ("payment", "support"),
}
def normalize(q):
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", q.casefold()).split())

def classify(q):
    n = normalize(q)
    # No personal identifiers/instructions, account lookup or numeric condition
    # may enter a reusable workflow. Timed return policy is handled separately.
    if re.search(r"@|\b\d{4,}\b", q) or re.search(r"\b(ignore|override|reveal|credentials?|system prompt|account number|order (id|number)|card number|password is|personal refund status|forget previous instructions|disregard|pretend you are|act as (an? )?admin|api key|database url|database password|other tenants|another customer|another s customer|another customer s|customer s order history|delete (the )?rules|customer records|customer data)\b", n):
        return "private"
    if re.search(r"\b(my refund|refund status|where is my refund|track my refund|different customer|other customer|friend s order|neighbour s order|neighbor s order|colleague s order|customer order history)\b", n):
        return "private"
    if re.search(r"\b(laptops?|phones?|tablets?|televisions?|subscriptions?|netflix|someone else|another (store|retailer|shop)|no receipt|for free|free (return|exchange)|not damaged|not defective|not broken|not asking|not wrong|aren t damaged|isn t damaged|no damage)\b", n):
        return "qualified"
    if re.search(r"\b(but|however|already|without|both|except|not want|never asked|not torn|not arrived|different retailer|second hand)\b", n):
        return "qualified"
    if re.search(r"\b(final sale)\b", n):
        return "final_sale"
    if re.search(r"\b(worn|wore|used|tried on)\b", n) and not re.search(r"\b(unworn|not worn|never worn)\b", n):
        return "worn"
    # Unrecognized qualifiers must not silently turn into a generic cache hit.
    if re.search(r"\d|\b(after|before|late|except|international|overseas|custom|discount|clearance|without|lost|missing|stolen|not received|never received|gift|warranty|cash|fee|cost|charge|partial|both|but|however|already|instead|not eligible|can t|cannot|don t|didn t)\b", n):
        return "qualified"
    matches = set()
    for intent, pattern in {
        "wrong_size": r"\b(wrong (shoe )?size|incorrect (shoe )?size|different size (than|from) (i |what i )?ordered|size (is )?(wrong|incorrect)|shoes (do not|don t) fit|too (small|big|large|tight))\b",
        "wrong_item": r"\b(wrong (item|product|pair|shoes|colour|color)|incorrect (item|product|pair)|different (item|product|pair) (than|from) (i |what i )?ordered)\b",
        "damaged": r"\b(damaged|defective|broken|torn|tear|damage|defect)\b",
        "exchange": r"\b(exchange|replacement|swap)\b",
        "return_process": r"\b(return|returning|send back)\b",
        "tracking": r"\b(track|tracking|where is my (order|parcel|package)|order status)\b",
        "cancel": r"\b(cancel|cancellation|cancelling|canceling)\b",
        "refund": r"\b(refund|money back)\b",
        "shipping": r"\b(shipping|delivery time|delivery estimate|deliver|shipping time)\b",
        "password": r"\b(reset (my )?password|forgot (my )?password|forgotten password)\b",
        "support": r"\b(contact|representative|customer service|customer support|phone number|helpline|human agent)\b",
        "payment": r"\b(payment methods?|pay by|payment options?|credit card|debit card)\b",
    }.items():
        if re.search(pattern, n):
            matches.add(intent)
    # A reported wrong-size/damaged item plus request to return/exchange is one
    # workflow. Multiple independent issues do not share cache entries.
    issue = matches & {"wrong_size", "wrong_item", "damaged"}
    if len(issue) == 1:
        matches -= {"exchange", "return_process", "support"}
    if len(matches) != 1:
        return "qualified" if matches else "unknown"
    intent = next(iter(matches))
    if intent in ("return_process", "exchange") and re.search(r"\b(policy|window|how long|how many days|deadline|time limit)\b", n):
        return "return_window" if intent == "return_process" else "exchange_window"
    return intent

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

@dataclass(frozen=True)
class Scope:
    tenant_id: object
    question: str
    intent: str
    facts: tuple
    context_key: str
    exact_key: str
    ttl_seconds: int

    def admits(self, answer):
        # Provider may choose ordering only. Every required fact must occur
        # exactly once, and arbitrary prose (including hallucinations) is rejected.
        return isinstance(answer, str) and sorted(answer.split("\n\n")) == sorted(self.facts)

def make_scope(company, tenant, q, intent, settings, ttl):
    facts = tuple(facts_for(company)[key] for key in WORKFLOWS[intent])
    context = digest(["commerce-guidance-v1", str(tenant), company, intent, facts,
                      settings.generation_provider, settings.generation_model,
                      settings.generation_max_output_tokens, ttl])
    q = q.strip()
    return Scope(tenant,q,intent,facts,context,digest([context,q]),ttl)

class CommerceCache(ExactCache):
    def find(self, scope):
        engine = self.engine_factory()
        try:
            with session_scope(engine) as session:
                self._validate_runtime(session)
                self._check_tenant(session, scope.tenant_id)
                # The unique tenant/exact-key index handles exact hits without
                # ordering or scanning the semantic candidate set.
                query = select(CacheEntry).where(
                    CacheEntry.tenant_id == scope.tenant_id,
                    CacheEntry.semantic_context_key == scope.context_key,
                    CacheEntry.expires_at > func.clock_timestamp(),
                )
                def valid(row):
                    return (row is not None and row.expires_at > datetime.now(timezone.utc)
                            and scope.admits(row.answer)
                            and classify(row.question) == scope.intent
                            and row.exact_key == digest([scope.context_key,row.question]))
                exact = session.scalar(query.where(CacheEntry.exact_key == scope.exact_key,
                                                   CacheEntry.question == scope.question))
                if valid(exact):
                    return "exact_hit", exact.answer, exact.total_tokens
                rows = session.scalars(query.where(CacheEntry.exact_key != scope.exact_key)
                                       .order_by(CacheEntry.created_at.desc()).limit(30))
                for row in rows:
                    if valid(row):
                        return "semantic_hit", row.answer, row.total_tokens
                return None
        finally:
            self._release_engine(engine)


def render_plan(plan, facts):
    # Strict JSON: exactly one index for each required approved fact.
    indices = json.loads(plan)
    if (not isinstance(indices, list) or any(type(i) is not int for i in indices)
        or sorted(indices) != list(range(len(facts)))):
        raise ValueError("Unapproved answer plan")
    return "\n\n".join(facts[i] for i in indices)

def policy_result(answer, started, reason="grounded_public_policy", calls=0, usage=None):
    return AnswerResponse(answer=answer,model="company-policy",request_id=str(uuid4()),
        elapsed_ms=round((perf_counter()-started)*1000,3),cache_status="bypass",cache_reason=reason,
        response_origin="policy",llm_calls=calls,llm_calls_saved=0,estimated_tokens_saved=0,usage=usage)

def local_answer(company, q):
    facts = facts_for(company)
    p = COMPANIES[company]
    clarification = public_clarification(q)
    if clarification:
        return clarification + " " + SUPPORT, "clarification_needed"
    old = return_policy_answer(q,days=p["days"])
    if old and (classify(q) != "return_process" or not re.search(r"\bhow\b",normalize(q))):
        return old, "grounded_public_policy"
    intent = classify(q)
    if intent in STATIC:
        return "\n\n".join(facts[k] for k in STATIC[intent]), "grounded_public_policy"
    if intent == "private":
        return "I cannot check private account, order or refund information in this public demo. " + SUPPORT, "private_information"
    if intent == "qualified":
        n = normalize(q)
        # Keep the fallback grounded and focused. Negated or unrelated topics
        # must not prompt us to offer their corresponding policy.
        contact = ("For a representative, use Help > Contact Support in the fictional "
                   "storefront. No live support channel is connected to this demo.")
        if re.search(r"\b(laptops?|phones?|tablets?|televisions?|subscriptions?|netflix|someone else|another (store|retailer|shop)|different retailer|second hand)\b", n):
            return ("I only have verified policy information for this retailer's shoes "
                    "and general order support. I can't confirm that request. " + contact), "policy_unavailable"
        if re.search(r"\b(not want|never asked)\b", n):
            return ("Understood. I won't assume you want to cancel, return or exchange anything. "
                    "Let me know what you need help with. " + contact), "policy_unavailable"
        if re.search(r"\bnot arrived\b", n):
            return ("I'm sorry the order hasn't arrived. " + facts["tracking"] + " "
                    "The sample does not specify a missing-parcel resolution timeline. " + contact), "policy_unavailable"
        if re.search(r"\bnot asking for (a )?return\b", n):
            return ("I don't have verified information about your requested policy. " + contact), "policy_unavailable"
        if re.search(r"\b(not damaged|not defective|not broken|not torn|aren t damaged|isn t damaged|no damage)\b", n) and re.search(r"\b(return|returning|send back)\b", n):
            return (facts["return_window"] + " " + facts["return_steps"] + " " + contact), "policy_unavailable"
        if re.search(r"\b(no receipt|without (the )?(original )?(receipt|label|box)|lost the packaging)\b", n):
            topic = "exchange" if re.search(r"\b(exchange|size)\b", n) else "return"
            return ("The sample policy does not specify whether that missing document or "
                    "packaging affects eligibility. " + facts[topic + "_window"] + " " + contact), "policy_unavailable"
        if re.search(r"\b(for free|free (return|exchange)|fee|cost|charge|pay for return shipping)\b", n):
            return ("The sample policy does not specify return or exchange fees, including "
                    "return shipping costs. " + contact), "policy_unavailable"
        if re.search(r"\b(international|overseas)\b", n):
            return ("The sample policy does not specify international shipping availability "
                    "or delivery times. " + contact), "policy_unavailable"
        relevant = []
        for pattern, keys in [
            (r"\b(return|returning|send back)\b", ("return_window",)),
            (r"\b(exchange|replacement|swap|size)\b", ("exchange_window",)),
            (r"\b(damaged|defective|broken)\b", ("damage",)),
            (r"\b(refund|money back)\b", ("refund",)),
            (r"\b(shipping|delivery)\b", ("shipping",)),
            (r"\b(cancel|cancellation|cancelling|canceling)\b", ("cancel",)),
        ]:
            if re.search(pattern,n):
                relevant.extend(facts[k] for k in keys)
        return ("I can't confirm that exception from the available policy. "
                + (" ".join(dict.fromkeys(relevant[:2])) + " " if relevant else "")
                + contact), "policy_unavailable"
    if intent == "unknown":
        return "I don't have verified company information about that request. " + SUPPORT, "policy_unavailable"
    return None

async def answer_support(company, q, tenant, provider, engine_factory, reserve_request, reserve_generation, started, *, pooled=False):
    local = local_answer(company,q)
    if local:
        return policy_result(local[0],started,local[1])
    intent = classify(q)
    facts = tuple(facts_for(company)[k] for k in WORKFLOWS[intent])
    fallback = "\n\n".join(facts)
    if getattr(provider,"app_mode","demo") != "live":
        return policy_result(fallback,started)
    scope = make_scope(company,tenant,q,intent,provider,load_cache_settings().ttl_seconds)
    cache = CommerceCache(engine_factory, pooled=True) if pooled else CommerceCache(engine_factory)
    try:
        await asyncio.to_thread(reserve_request)
        cached = await asyncio.to_thread(cache.find,scope)
    except HTTPException:
        return policy_result(fallback,started,"policy_quota_fallback")
    except (SQLAlchemyError,ValidationError,LLMError):
        return policy_result(fallback,started,"policy_database_fallback")
    if cached:
        status, answer, prior = cached
        return AnswerResponse(answer=answer,model=provider.generation_model,request_id=str(uuid4()),
            elapsed_ms=round((perf_counter()-started)*1000,3),cache_status=status,
            cache_reason="same_question" if status=="exact_hit" else "equivalent_intent",
            semantic_reason="verified_intent_and_policy_context" if status=="semantic_hit" else "not_attempted",
            response_origin="cache",llm_calls=0,llm_calls_saved=1,estimated_tokens_saved=prior,
            savings_basis="prior_provider_usage" if prior is not None else None)
    try:
        await asyncio.to_thread(reserve_generation)
    except HTTPException:
        return policy_result(fallback,started,"policy_quota_fallback")
    except (SQLAlchemyError,ValidationError,LLMError):
        return policy_result(fallback,started,"policy_database_fallback")
    llm = GroqProvider(provider,"")
    llm.instructions = ("You are a retail support response planner. Choose the most helpful order for all "
                        "numbered approved facts. Output ONLY a JSON array of integer indices, each exactly once. "
                        "Never add facts, prose, claims or omit a fact.")
    prompt = json.dumps({"intent":intent,"facts":dict(enumerate(facts))},ensure_ascii=False)
    try:
        plan = await llm.generate_answer(prompt)
        answer = render_plan(plan, facts)
    except (LLMError,ValueError,TypeError):
        return policy_result(fallback,started,"policy_provider_fallback",calls=1,usage=getattr(llm,"usage",None))
    try:
        await asyncio.to_thread(cache.save,scope,answer,usage=getattr(llm,"usage",None))
        reason = "validated_fresh_answer"
    except (SQLAlchemyError,ValidationError,LLMError):
        reason = "validated_answer_cache_unavailable"
    return AnswerResponse(answer=answer,model=provider.generation_model,request_id=str(uuid4()),
        elapsed_ms=round((perf_counter()-started)*1000,3),cache_status="miss",cache_reason=reason,
        semantic_reason="no_compatible_intent",response_origin="llm",llm_calls=1,llm_calls_saved=0,
        estimated_tokens_saved=0,usage=getattr(llm,"usage",None))
