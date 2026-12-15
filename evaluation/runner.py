"""Measure the existing /ask route with real SQL and deterministic fake providers."""

from collections import Counter
from contextlib import ExitStack, nullcontext
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, event, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.config import Settings
from app.database import session_scope
from app.embeddings import EmbeddingError, QuestionEmbedding
from app.exact_cache import ExactCache, prepare_scope
from app.llm import LLMError, build_instructions, load_faq
from app.main import app
from app.models import CacheEntry, Tenant
from app.semantic_cache import SemanticCache
from evaluation.metrics import cost_scenario, summarize, token_estimate


ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = Path(__file__).with_name("dataset.json")
REFUSAL = "This public FAQ cannot answer that request."
VECTORS = {"unworn": (1.0, 0.0, 0.0), "worn": (0.999, 0.01, 0.0), "password": (0.0, 0.0, 1.0)}


def load_dataset(path=DATASET_PATH):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    cases = data["cases"]
    if not cases or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Evaluation cases need unique identifiers")
    for case in cases:
        if (case["intent"] is not None and case["intent"] not in data["answers"]
                or not isinstance(case["policy_eligible"], bool) or not case["question"].strip()):
            raise ValueError("Invalid evaluation label")
    return data


class Evaluator:
    def __init__(self, engine, dataset=None):
        self.engine = engine
        self.data = dataset if dataset is not None else load_dataset()
        self.by_question = {row["question"]: row for row in self.data["cases"]}
        self.faq = load_faq()
        self.instructions = build_instructions(self.faq)
        self.tenant, self.other = uuid4(), uuid4()
        self.calls = Counter()
        self.failure = None

    def engine_factory(self):
        # Match the production per-operation lifecycle, not an artificial pooled optimization.
        engine = create_engine(self.engine.url, pool_pre_ping=True, hide_parameters=True,
                               connect_args={"connect_timeout": 5})

        def connected(*args):
            self.calls["db_connections"] += 1

        event.listen(engine, "connect", connected)
        return engine

    async def generate(self, question):
        self.calls["generation"] += 1
        if self.failure in ("llm", "llm_timeout", "llm_auth", "llm_rate_limit"):
            code = {"llm": 502, "llm_timeout": 504, "llm_auth": 503, "llm_rate_limit": 503}[self.failure]
            raise LLMError(code, "Evaluation provider unavailable.")
        intent = self.by_question.get(question, {}).get("intent")
        answer = self.data["answers"].get(intent, REFUSAL)
        self.calls["input_tokens"] += token_estimate(self.instructions + "\n" + question)
        self.calls["output_tokens"] += token_estimate(answer)
        return answer

    async def embed(self, question):
        self.calls["embedding"] += 1
        if self.failure in ("embedding", "embedding_timeout"):
            raise EmbeddingError("embedding_timeout" if self.failure.endswith("timeout") else "embedding_provider_failure")
        case = self.by_question[question]
        values = tuple(case.get("vector", VECTORS[case["intent"]]))
        self.calls["embedding_tokens"] += token_estimate(question)
        return QuestionEmbedding(values, "text-embedding-3-small", 3)

    def provider(self):
        return SimpleNamespace(settings=Settings(openai_model=os.environ["OPENAI_MODEL"]),
                               instructions=self.instructions, generate_answer=self.generate)

    def __enter__(self):
        self.stack = ExitStack()
        try:
            self.stack.enter_context(patch.dict(os.environ, {
                "APP_MODE": "live", "LLM_PROVIDER": "openai", "SMARTCACHE_API_KEY": "fictional-evaluation-credential-not-a-real-key",
                "REQUESTS_PER_MINUTE": "10000",
                "OPENAI_API_KEY": "", "OPENAI_MODEL": "fictional-evaluation-model",
                "OPENAI_TIMEOUT_SECONDS": "30", "OPENAI_MAX_OUTPUT_TOKENS": "1024",
                "CACHE_TENANT_ID": str(self.tenant), "CACHE_TTL_SECONDS": "3600",
                "SEMANTIC_CACHE_ENABLED": "true", "OPENAI_EMBEDDING_MODEL": "text-embedding-3-small",
                "OPENAI_EMBEDDING_DIMENSIONS": "3", "EMBEDDING_TIMEOUT_SECONDS": "10",
                "SEMANTIC_SIMILARITY_THRESHOLD": "0.95",
            }))
            for target in ("app.llm.AsyncOpenAI", "app.embeddings.AsyncOpenAI"):
                self.stack.enter_context(patch(target, side_effect=AssertionError("Live clients forbidden in evaluation")))
            self.exact = ExactCache(self.engine_factory)
            self.semantic = SemanticCache(self.engine_factory)
            self.stack.enter_context(patch("app.main.create_cache_store", return_value=self.exact))
            self.stack.enter_context(patch("app.semantic_cache.create_semantic_store", return_value=self.semantic))
            self.stack.enter_context(patch("app.main.create_provider", side_effect=self.provider))
            self.stack.enter_context(patch("app.semantic_cache.create_embedding_provider",
                                           return_value=SimpleNamespace(embed=self.embed)))
            with session_scope(self.engine) as session:
                session.add_all([Tenant(id=self.tenant, name="Fictional Evaluation Northstar"),
                                 Tenant(id=self.other, name="Fictional Evaluation Other")])
            self.client = self.stack.enter_context(TestClient(app, headers={
                "Authorization": "Bearer fictional-evaluation-credential-not-a-real-key"}))
            return self
        except BaseException:
            self.stack.close()
            raise

    def __exit__(self, *args):
        try:
            with session_scope(self.engine) as session:
                session.execute(delete(CacheEntry).where(CacheEntry.tenant_id.in_([self.tenant, self.other])))
                session.execute(delete(Tenant).where(Tenant.id.in_([self.tenant, self.other])))
        finally:
            self.stack.close()

    def reset(self, mode="semantic", warm=True):
        self.failure = None
        os.environ.update(CACHE_TENANT_ID=str(self.tenant), OPENAI_MODEL="fictional-evaluation-model",
                          SEMANTIC_CACHE_ENABLED="true" if mode == "semantic" else "false")
        with session_scope(self.engine) as session:
            session.execute(delete(CacheEntry).where(CacheEntry.tenant_id.in_([self.tenant, self.other])))
        if warm and mode != "uncached":
            for case in self.data["cases"][:3]:
                scope, _ = prepare_scope(case["question"])
                if mode == "semantic":
                    self.exact.save(scope, self.data["answers"][case["intent"]],
                                    embedding=QuestionEmbedding(VECTORS[case["intent"]], "text-embedding-3-small", 3))
                else:
                    self.exact.save(scope, self.data["answers"][case["intent"]])
        if mode == "uncached":
            os.environ["CACHE_TENANT_ID"] = ""
        self.calls.clear()  # Seed/warmup costs are excluded and disclosed.

    def request(self, case, *, semantic_opportunity=False, tenant_id=None):
        before = self.calls.copy()
        body = {"question": case["question"]}
        if tenant_id is not None:
            body["tenant_id"] = str(tenant_id)
        started = perf_counter()
        response = self.client.post("/ask", json=body)
        wall_ms = (perf_counter() - started) * 1000
        result = response.json()
        status = result.get("cache_status", "error")
        expected = self.data["answers"].get(case["intent"], REFUSAL)
        correct = result.get("answer") == expected
        delta = self.calls - before
        return {
            "id": case["id"], "category": case["category"], "intent": case["intent"],
            "policy_eligible": case["policy_eligible"], "semantic_opportunity": semantic_opportunity,
            "http_status": response.status_code, "cache_status": status,
            "cache_reason": result.get("cache_reason"), "semantic_reason": result.get("semantic_reason"),
            "wall_ms": wall_ms, "handler_ms": result.get("elapsed_ms"),
            "answer_correct": correct, "correct_reuse": bool(case["intent"]) and correct,
            "generation_calls": delta["generation"], "embedding_calls": delta["embedding"],
            "db_connections": delta["db_connections"],
            "estimated_input_tokens": delta["input_tokens"], "estimated_output_tokens": delta["output_tokens"],
            "estimated_embedding_tokens": delta["embedding_tokens"],
        }

    def workload(self, mode, state, repeats=3):
        rows = []
        for repeat in range(repeats):
            self.reset(mode, warm=state == "warm")
            exact_known = {case["question"] for case in self.data["cases"][:3]} if state == "warm" and mode != "uncached" else set()
            intents_known = set(self.data["answers"]) if exact_known else set()
            for case in self.data["cases"]:
                opportunity = bool(case["intent"] in intents_known and case["question"] not in exact_known)
                row = self.request(case, semantic_opportunity=opportunity)
                row["repeat"] = repeat
                rows.append(row)
                if row["cache_reason"] == "stored":
                    exact_known.add(case["question"])
                    intents_known.add(case["intent"])
        result = summarize(rows)
        result["db_connections"] = sum(row["db_connections"] for row in rows)
        result["rows"] = rows
        return result

    def compatibility(self):
        results = []
        canonical, alias = self.data["cases"][0], self.data["cases"][6]
        for scenario in ("other_tenant", "tenant_assertion", "expired", "tampered_answer", "faq", "prompt", "model", "embedding_version"):
            self.reset()
            stack = ExitStack()
            try:
                case, tenant_id = alias, None
                if scenario == "other_tenant":
                    os.environ["CACHE_TENANT_ID"] = str(self.other)
                elif scenario == "tenant_assertion":
                    tenant_id = self.other
                elif scenario in ("expired", "tampered_answer", "embedding_version"):
                    values = {"expired": {"expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)},
                              "tampered_answer": {"answer": "Fictional private account 48321"},
                              "embedding_version": {"embedding_version": "incompatible-version"}}[scenario]
                    with session_scope(self.engine) as session:
                        session.execute(update(CacheEntry).where(CacheEntry.tenant_id == self.tenant).values(**values))
                    if scenario == "tampered_answer":
                        case = canonical
                elif scenario == "faq":
                    stack.enter_context(patch("app.exact_cache.load_faq", return_value=self.faq.replace("30 days", "14 days")))
                elif scenario == "prompt":
                    stack.enter_context(patch("app.exact_cache.build_instructions", side_effect=lambda faq: "Changed instructions " + build_instructions(faq)))
                else:
                    os.environ["OPENAI_MODEL"] = "different-fictional-evaluation-model"
                row = self.request(case, tenant_id=tenant_id)
                row.update(scenario=scenario, passed=(row["http_status"] == 403 if scenario == "tenant_assertion"
                           else row["cache_status"] not in ("exact_hit", "semantic_hit")))
                results.append(row)
            finally:
                stack.close()
        return results

    def failures(self, outage=None):
        rows = []
        case = self.data["cases"][0]
        for scenario in ("postgres", "embedding", "embedding_timeout", "llm", "llm_timeout", "llm_auth", "llm_rate_limit"):
            self.reset(warm=False)
            self.failure = scenario
            context = (outage() if outage is not None else patch.object(self.exact, "lookup", side_effect=SQLAlchemyError("injected unavailable DB"))) if scenario == "postgres" else nullcontext()
            with context:
                row = self.request(case)
            expected = {"llm": 502, "llm_timeout": 504, "llm_auth": 503, "llm_rate_limit": 503}.get(scenario, 200)
            row.update(scenario=scenario, passed=row["http_status"] == expected,
                       injection="actual isolated container pause" if scenario == "postgres" and outage is not None
                       else "deterministic application-boundary fault")
            rows.append(row)
        return rows


def run_evaluation(engine, repeats=3, outage=None, progress=print):
    data = load_dataset()
    with Evaluator(engine, data) as evaluator:
        workloads = {}
        for state in ("cold", "warm"):
            for mode in ("uncached", "exact_only", "semantic"):
                name = f"{state}_{mode}"
                progress(f"Measuring {name} (mock providers, real PostgreSQL)")
                workloads[name] = evaluator.workload(mode, state, repeats)
        sweeps = {}
        for threshold in (0.8, 0.95, 0.999):
            os.environ["SEMANTIC_SIMILARITY_THRESHOLD"] = str(threshold)
            sweeps[str(threshold)] = evaluator.workload("semantic", "warm", 1)
        os.environ["SEMANTIC_SIMILARITY_THRESHOLD"] = "0.95"
        compatibility = evaluator.compatibility()
        failures = evaluator.failures(outage)
        projection = list(SemanticCache._query(prepare_scope(data["cases"][0]["question"])[0],
                          QuestionEmbedding(VECTORS["unworn"], "text-embedding-3-small", 3)).selected_columns.keys())
    files = sorted((ROOT / "app").rglob("*.py"))
    source_hash = hashlib.sha256(b"".join(str(file.relative_to(ROOT)).encode() + file.read_bytes() for file in files)).hexdigest()
    return {
        "metadata": {"provider_mode": "MOCKED: no paid API calls", "actual_api_calls": 0,
                     "run_at": datetime.now(timezone(timedelta(hours=5, minutes=30))).isoformat(),
                     "security_controls": "Bearer service authentication; fixed server tenant; PostgreSQL forced RLS with immutable role binding",
                     "actual_api_token_usage": None, "mock_provider_delay_ms": 0,
                     "dataset_sha256": hashlib.sha256(DATASET_PATH.read_bytes()).hexdigest(),
                     "source_sha256": source_hash, "dataset_version": data["version"],
                     "python": platform.python_version(), "platform": platform.platform(),
                     "packages": {name: importlib.metadata.version(name) for name in ("fastapi", "SQLAlchemy", "psycopg", "pgvector")},
                     "cases": len(data["cases"]), "repeats": repeats,
                     "categories": dict(Counter(case["category"] for case in data["cases"])),
                     "seed_entries": 3, "dimensions": 3, "threshold": 0.95,
                     "timing": "perf_counter around TestClient request; real SQL, no TCP HTTP or provider latency",
                     "semantic_selected_columns": projection},
        "workloads": workloads, "threshold_sweep": sweeps, "compatibility": compatibility,
        "failures": failures,
        "cost_estimate": cost_scenario(workloads["warm_uncached"], workloads["warm_semantic"]),
    }
