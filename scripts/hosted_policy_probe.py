"""A bounded hosted smoke burst, intentionally NOT a capacity or cache benchmark."""
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request, build_opener, HTTPRedirectHandler
import json
from time import perf_counter

ORIGIN="https://smartcache-ai.vercel.app"
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        return None

def request(i):
    company, days = ("northstar",30) if i%2==0 else ("harbor",14)
    payload={"company":company,"question":"What is your exchange window?"}
    req=Request(ORIGIN+"/demo/company/ask",data=json.dumps(payload).encode(),headers={"Content-Type":"application/json"})
    start=perf_counter()
    with build_opener(NoRedirect()).open(req,timeout=15) as resp:
        answer=json.load(resp)
        assert resp.status==200
    assert answer["response_origin"]=="policy" and answer["llm_calls"]==0
    assert f"{days} days" in answer["answer"] and "stock" in answer["answer"]
    return round((perf_counter()-start)*1000,2)

def main():
    timings=[]
    # Four waves, three concurrent requests, 12 absolute maximum, no retries.
    # Stop after the first failed wave instead of escalating traffic.
    with ThreadPoolExecutor(max_workers=3) as pool:
        for start in range(0,12,3):
            timings.extend(pool.map(request,range(start,start+3)))
    print(json.dumps({"requests":len(timings),"concurrency":3,"provider_calls":0,
          "wall_latency_ms":timings,"p50_ms":sorted(timings)[5],"max_ms":max(timings),
          "scope":"Hosted policy-only HTTP, not cache capacity"},indent=2))
if __name__=="__main__":
    main()
