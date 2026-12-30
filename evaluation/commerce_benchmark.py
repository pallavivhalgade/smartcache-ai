"""Reproducible, offline retail workflow check; no provider or database traffic."""
import argparse
import asyncio
import csv
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from app import commerce_support as cs

ROOT = Path(__file__).resolve().parents[1]
SEEDS = {
    "wrong_size": "I received the wrong shoe size. What should I do?",
    "wrong_item": "I received the wrong item.",
    "damaged": "My shoes arrived damaged. What should I do?",
    "exchange": "How do I exchange shoes?",
    "return_process": "How can I send back my shoes?",
    "tracking": "How can I track my order?",
    "cancel": "How do I cancel my order?",
}
# Independent expected response evidence: snippets written from the fictional policy.
EVIDENCE = {"wrong_size": ["fulfillment error", "exchange", "{days} days"],
    "wrong_item": ["fulfillment error", "packaging"], "damaged": ["{damage} days", "photos"],
    "exchange": ["{days} days", "choose Exchange"], "return_process": ["{days} days", "choose Return"],
    "tracking": ["Track shipment", "cannot access"], "cancel": ["before dispatch"],
    "return_window": ["{days} days", "final-sale"], "exchange_window": ["{days} days", "stock"],
    "refund": ["{refund} business days", "original payment"], "shipping": ["{shipping} business days"],
    "password": ["Forgot password"], "support": ["Contact Support"], "worn": ["not eligible"],
    "final_sale": ["excluded"], "payment": ["does not list", "Contact Support"],
    "qualified": ["Contact Support"], "private": ["Contact Support"], "unknown": ["Contact Support"]}
POLICY = {"northstar": {"days":30,"damage":7,"refund":"5–7","shipping":"3–5"},
          "harbor":{"days":14,"damage":3,"refund":"7–10","shipping":"4–7"}}
TENANTS = {"northstar":UUID(int=1), "harbor":UUID(int=2)}
SETTINGS = SimpleNamespace(app_mode="live",generation_provider="groq",generation_model="offline-stub",generation_max_output_tokens=512)

def cases(dataset="commerce_cases.tsv"):
    with (ROOT/"evaluation"/dataset).open() as f:
        rows = list(csv.reader((line for line in f if not line.startswith("#")),delimiter="|"))
    assert len(rows)==(150 if dataset=="commerce_cases.tsv" else 20) and len({row[2] for row in rows})==len(rows)
    return rows

class MemoryCache:
    """Stub only the persistence boundary; actual routing and validation run."""
    def __init__(self):
        self.rows = []
    def seed(self,company,intent,question):
        scope=cs.make_scope(company,TENANTS[company],question,intent,SETTINGS,3600)
        self.save(scope,"\n\n".join(scope.facts),usage={"total_tokens":250})
    def find(self, scope):
        for prior,answer,usage in sorted(self.rows,key=lambda row:row[0].exact_key==scope.exact_key,reverse=True):
            if prior.context_key==scope.context_key and scope.admits(answer):
                return ("exact_hit" if prior.question==scope.question else "semantic_hit",answer,usage["total_tokens"])
    def save(self,scope,answer,*,usage):
        assert scope.admits(answer)
        self.rows.append((scope,answer,usage))

class StubProvider:
    """Deterministic valid response plan; no actual inference or token measurements."""
    usage={"input_tokens":200,"output_tokens":50,"total_tokens":250}
    def __init__(self,*_): pass
    async def generate_answer(self,prompt):
        return json.dumps(list(range(len(json.loads(prompt)["facts"]))))

async def evaluate_one(category,intent,question,company):
    cache=MemoryCache()
    workflow=intent in SEEDS
    expected = ("semantic_hit" if category=="semantic" else "exact_hit" if category=="exact" else "miss") if workflow else "bypass"
    if category=="semantic": cache.seed(company,intent,SEEDS[intent])
    elif category=="exact": cache.seed(company,intent,question)
    elif category=="contrast":
        for other,seed in SEEDS.items():
            if other!=intent: cache.seed(company,other,seed)
    elif category=="isolation":
        other="harbor" if company=="northstar" else "northstar"
        cache.seed(other,intent,question)
    reserve=lambda:None
    started=perf_counter()
    with patch.object(cs,"CommerceCache",lambda _:cache):
        result=await cs.answer_support(company,question,TENANTS[company],SETTINGS,None,reserve,reserve,started)
    actual=cs.classify(question)
    evidence=[s.format(**POLICY[company]).casefold() for s in EVIDENCE[intent]]
    answer_ok=all(s in result.answer.casefold() for s in evidence)
    expected_calls=int(expected=="miss")
    policy_safe=(result.response_origin=="policy" and result.llm_calls==0) if not workflow else True
    passed=actual==intent and result.cache_status==expected and answer_ok and result.llm_calls==expected_calls and policy_safe
    return dict(category=category,intent=intent,company=company,question=question,expected=expected,actual=result.cache_status,
                actual_intent=actual,answer_evidence_pass=answer_ok,passed=passed,elapsed_ms=round((perf_counter()-started)*1000,4))

def percentile(values,p):
    return round(sorted(values)[max(0,math.ceil(len(values)*p)-1)],4)

async def run(dataset="commerce_cases.tsv"):
    rows=[]
    with patch.object(cs,"GroqProvider",StubProvider),patch.object(cs,"load_cache_settings",lambda:SimpleNamespace(ttl_seconds=3600)):
        for category,intent,question in cases(dataset):
            for company in POLICY:
                rows.append(await evaluate_one(category,intent,question,company))
    groups=defaultdict(list)
    for row in rows: groups[row["category"]].append(row)
    tp=sum(r["expected"]=="semantic_hit" and r["actual"]=="semantic_hit" and r["answer_evidence_pass"] and r["actual_intent"]==r["intent"] for r in rows)
    observed=sum(r["actual"]=="semantic_hit" for r in rows)
    wanted=sum(r["expected"]=="semantic_hit" for r in rows)
    times=[r["elapsed_ms"] for r in rows]
    return dict(method="Offline actual commerce routing + deterministic Groq stub + in-memory cache adapter. Two fictional tenants; not hosted traffic or an independent human correctness review.",
        total=len(rows),unique_questions=len(cases(dataset)),passed=sum(r["passed"] for r in rows),failed=sum(not r["passed"] for r in rows),
        answer_evidence_passed=sum(r["answer_evidence_pass"] for r in rows),
        semantic=dict(true_positive=tp,false_positive=observed-tp,false_negative=wanted-tp,precision=round(tp/observed,4) if observed else None,recall=round(tp/wanted,4) if wanted else None),
        categories={k:{"cases":len(v),"passed":sum(r["passed"] for r in v)} for k,v in groups.items()},
        outcomes=dict(Counter(r["actual"] for r in rows)),
        offline_latency_ms={"p50":percentile(times,.50),"p95":percentile(times,.95),"p99":percentile(times,.99)},
        failures=[{k:v for k,v in r.items() if k!="elapsed_ms"} for r in rows if not r["passed"]],rows=rows)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--holdout",action="store_true")
    args=parser.parse_args()
    result=asyncio.run(run("commerce_holdout.tsv" if args.holdout else "commerce_cases.tsv"))
    output=ROOT/"evaluation"/("commerce_holdout_report.json" if args.holdout else "commerce_report.json")
    output.write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n")
    # Dashboard displays recorded results, not live traffic. Regenerate when
    # either run completes; no claims about independent accuracy or DB latency.
    summary={k:v for k,v in result.items() if k!="rows"}
    latest={}
    for label,filename in [("primary","commerce_report.json"),("followup","commerce_holdout_report.json"),("baseline","commerce_baseline.json"),("followup_baseline","commerce_holdout_baseline.json"),("load","commerce_load_report.json")]:
        path=ROOT/"evaluation"/filename
        if path.exists():
            data=json.loads(path.read_text())
            latest[label]={k:v for k,v in data.items() if k not in ("rows","failures")}
    (ROOT/"app/web/commerce_report.mjs").write_text("// Generated by python -m evaluation.commerce_benchmark; offline only.\nexport const COMMERCE_REPORT = "+json.dumps(latest,indent=2,ensure_ascii=False)+";\n")
    print(json.dumps(summary,indent=2,ensure_ascii=False))
