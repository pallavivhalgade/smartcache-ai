"""120 simulated concurrent warm-cache requests. No network or real inference."""
import asyncio
import json
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch
from evaluation.commerce_benchmark import MemoryCache, SETTINGS, TENANTS, SEEDS, percentile
from app import commerce_support as cs

async def run():
    cache=MemoryCache()
    for company in TENANTS:
        for intent,q in SEEDS.items():
            cache.seed(company,intent,q)
    limiter=asyncio.Semaphore(10)
    def no_generation():
        raise AssertionError("A warmed-cache test reached generation reservation")
    async def one(i):
        async with limiter:
            company="harbor" if i%2 else "northstar"
            intent=list(SEEDS)[i%len(SEEDS)]
            question=SEEDS[intent]
            started=perf_counter()
            result=await cs.answer_support(company,question,TENANTS[company],SETTINGS,None,lambda:None,no_generation,started)
            return {"passed":result.cache_status=="exact_hit" and result.llm_calls==0,
                    "elapsed_ms":round((perf_counter()-started)*1000,4)}
    started=perf_counter()
    with patch.object(cs,"CommerceCache",lambda _: cache),patch.object(cs,"load_cache_settings",lambda:SimpleNamespace(ttl_seconds=3600)):
        results=await asyncio.gather(*(one(i) for i in range(120)))
    duration=perf_counter()-started
    return {"method":"Local handler, warm in-memory cache adapter; no network or DB/provider latency. Not a hosting capacity result.",
            "requests":120,"concurrency":10,"passed":sum(r["passed"] for r in results),
            "failed":sum(not r["passed"] for r in results),"duration_seconds":round(duration,4),
            "real_provider_calls":0,"latency_ms":{f"p{p}":percentile([r["elapsed_ms"] for r in results],p/100) for p in (50,95,99)}}

if __name__=="__main__":
    report=asyncio.run(run())
    path=Path(__file__).parent/"commerce_load_report.json"
    path.write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,indent=2))
