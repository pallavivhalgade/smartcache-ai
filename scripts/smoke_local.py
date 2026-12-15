"""Real loopback HTTP smoke test using disposable PostgreSQL and offline providers."""

import json
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from time import perf_counter, sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from app.manage import provision
from evaluation.postgres import IsolatedPostgres
from evaluation.metrics import latency_summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--load-requests", type=int, default=0)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--outage", action="store_true")
    args = parser.parse_args()
    if not 0 <= args.load_requests <= 200 or not 1 <= args.concurrency <= 8:
        parser.error("Use 0-200 load requests and concurrency 1-8")
    with IsolatedPostgres() as database:
        tenant, role = uuid4(), "smoke_" + uuid4().hex
        password, key = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        provision(database.engine, tenant, role, password)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        env = os.environ.copy()
        env.update(APP_MODE="demo", OPENAI_API_KEY="", OPENAI_MODEL="", SMARTCACHE_API_KEY=key,
                   DB_HOST="127.0.0.1", DB_PORT=str(database.settings.port), DB_NAME=database.settings.name,
                   DB_USER=role, DB_PASSWORD=password, CACHE_TENANT_ID=str(tenant),
                   CACHE_TTL_SECONDS="3600", CACHE_MAX_ENTRIES="1000", REQUESTS_PER_MINUTE="1000",
                   SEMANTIC_CACHE_ENABLED="true", OPENAI_EMBEDDING_MODEL="text-embedding-3-small",
                   OPENAI_EMBEDDING_DIMENSIONS="1536", SEMANTIC_SIMILARITY_THRESHOLD="0.95",
                   EMBEDDING_TIMEOUT_SECONDS="10", OPENAI_TIMEOUT_SECONDS="30", OPENAI_MAX_OUTPUT_TOKENS="1024")
        # Do not pass bootstrap/provider secrets to the HTTP server child.
        for name in ("RUNTIME_DB_PASSWORD", "TEST_DB_PASSWORD"):
            env.pop(name, None)
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--no-access-log"],
            cwd=Path(__file__).resolve().parents[1], env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        base = f"http://127.0.0.1:{port}"
        def request(path, question=None, authenticated=True):
            headers = {"Authorization": "Bearer " + key} if authenticated else {}
            payload = None
            if question is not None:
                headers["Content-Type"] = "application/json"
                payload = json.dumps({"question": question}).encode()
            with urlopen(Request(base + path, data=payload, headers=headers), timeout=50) as response:
                return response.read()
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("Local smoke server did not start")
                try:
                    request("/health", authenticated=False)
                    break
                except URLError:
                    sleep(0.1)
            else:
                raise RuntimeError("Local smoke server readiness deadline exceeded")
            assert b"SmartCache AI" in request("/", authenticated=False)
            assert b"ask-form" in request("/static/app.js", authenticated=False)
            assert json.loads(request("/ready")) == {"status": "ready", "mode": "demo"}
            try:
                request("/ask", "How do I reset my password?", authenticated=False)
                raise AssertionError("Unauthenticated request was accepted")
            except HTTPError as error:
                assert error.code == 401
            observations = []
            for question in ("How do I return unworn shoes?", "How do I return unworn shoes?",
                             "What is the process for returning shoes I have not worn?"):
                started = perf_counter()
                body = json.loads(request("/ask", question))
                assert body["answer"] and body["model"] == "offline-demo" and body["usage"] is None
                observations.append({"cache_status": body["cache_status"], "wall_ms": round((perf_counter()-started)*1000, 3)})
            assert [row["cache_status"] for row in observations] == ["miss", "exact_hit", "semantic_hit"]
            result = {"passed": True, "transport": "real loopback HTTP", "database": "isolated PostgreSQL restricted login",
                      "mode": "offline-demo", "paid_api_calls": 0, "observations": observations}
            if args.load_requests:
                def warm_hit(_):
                    started = perf_counter()
                    response = json.loads(request("/ask", "How do I return unworn shoes?"))
                    assert response["cache_status"] == "exact_hit" and response["model"] == "offline-demo"
                    return (perf_counter() - started) * 1000
                load_started = perf_counter()
                with ThreadPoolExecutor(max_workers=args.concurrency) as executor:
                    timings = list(executor.map(warm_hit, range(args.load_requests)))
                result["load"] = {"requests": args.load_requests, "concurrency": args.concurrency,
                                  "latency_ms": latency_summary(timings),
                                  "duration_seconds": round(perf_counter()-load_started, 3),
                                  "scope": "warm exact hits only; offline providers; local HTTP; diagnostic rate limit 1000/min"}
            if args.outage:
                started = perf_counter()
                with database.outage():
                    degraded = json.loads(request("/ask", "How do I return unworn shoes?"))
                    assert degraded["cache_reason"] == "database_unavailable"
                recovered = json.loads(request("/ask", "How do I return unworn shoes?"))
                assert recovered["cache_status"] == "exact_hit"
                result["outage"] = {"safe_fallback": True, "recovered_exact_hit": True,
                                    "pause_fallback_and_recovery_ms": round((perf_counter()-started)*1000, 3)}
            output = json.dumps(result, indent=2)
            Path("evaluation/local_smoke.json").write_text(output + "\n", encoding="utf-8")
            print(output)
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


if __name__ == "__main__":
    main()
