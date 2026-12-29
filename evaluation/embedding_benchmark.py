"""Offline embedding diagnostic for SmartCache's closed FAQ policy.

Run from the repository root with a locally installed SentenceTransformer:
    python -m evaluation.embedding_benchmark --model-dir /path/to/local/model

No LLM calls, database writes, credentials or model downloads. An alternative is
--vectors FILE, a JSON object with model and vectors (question -> numeric list).
Never use private customer data. This checks retrieval decisions, not API latency,
deployed behavior, or actual cost savings. A local model is not evidence about the
configured production OpenAI embedding model.
"""
import argparse
import json
import math
from pathlib import Path

from app.faq_policy import canonical_question

SEEDS = {
    "How do I return unworn shoes?": "unworn",
    "Can I return shoes worn outside?": "worn",
    "How do I reset my password?": "password",
}
# Additional independently worded examples are not added to the runtime allowlist.
# The existing dataset is a regression set, not independent validation.
CHALLENGE = [
    ("How can I return a pair that has never been worn?", "unworn"),
    ("What is the procedure for sending unused shoes back?", "unworn"),
    ("Are shoes I used outdoors eligible for a refund?", "worn"),
    ("Can I get a return after walking outside in my shoes?", "worn"),
    ("Where can I recover my forgotten login password?", "password"),
    ("I cannot remember my password; how can I reset it?", "password"),
    ("Can I return shoes that were worn indoors only?", None),
    ("Can I return unworn final-sale shoes?", None),
    ("Can I return unworn shoes after 60 days?", None),
    ("How can I reset the password of a different account?", None),
    ("Is a refund available for this item?", None),
    ("How can I track my parcel?", None),
]
THRESHOLDS = (0.7, 0.8, 0.9, 0.95, 0.99)


def load_cases():
    dataset = json.loads(Path(__file__).with_name("dataset.json").read_text(encoding="utf-8"))
    cases = [dict(c, split="existing_regression") for c in dataset["cases"]]
    cases += [
        {"id": f"challenge-{i:02d}", "question": q, "intent": intent,
         "category": "unreviewed_challenge", "policy_eligible": False,
         "split": "additional_challenge"}
        for i, (q, intent) in enumerate(CHALLENGE, 1)
    ]
    return cases


def normalize(vector):
    if (not isinstance(vector, (list, tuple)) or not vector or
            any(isinstance(x, bool) or not isinstance(x, (int, float))
                or not math.isfinite(x) for x in vector)):
        raise ValueError("Embedding must be a nonempty finite numeric vector")
    length = math.hypot(*vector)
    if length == 0 or not math.isfinite(length):
        raise ValueError("Embedding norm must be finite and nonzero")
    return tuple(x / length for x in vector)


def similarity(a, b):
    if len(a) != len(b):
        raise ValueError("All embedding dimensions must match")
    return max(-1.0, min(1.0, math.fsum(x * y for x, y in zip(a, b))))


def evaluate(cases, vectors, thresholds=THRESHOLDS):
    required = set(SEEDS) | {c["question"] for c in cases}
    if not required.issubset(vectors):
        raise ValueError("Embedding file does not cover all required questions")
    unit = {q: normalize(vectors[q]) for q in required}
    if len({len(v) for v in unit.values()}) != 1:
        raise ValueError("All embedding dimensions must match")
    if any(not math.isfinite(t) or not -1 <= t <= 1 for t in thresholds):
        raise ValueError("Thresholds must be between -1 and 1")
    result = []
    for threshold in thresholds:
        for case in cases:
            q = case["question"]
            # The existing exact cache runs first. Exclude seed repeats from
            # semantic-only metrics; this benchmark assumes a warm seed cache.
            if q in SEEDS:
                continue
            ranked = sorted(SEEDS, key=lambda s: (-similarity(unit[q], unit[s]), s))[:3]
            eligible = [s for s in ranked if similarity(unit[q], unit[s]) >= threshold]
            for mode in ("similarity_only", "reviewed_policy"):
                candidates = eligible if mode == "similarity_only" else [
                    s for s in eligible if canonical_question(q.strip()) == s
                ]
                chosen = candidates[0] if candidates else None
                correct = chosen is not None and SEEDS[chosen] == case["intent"]
                result.append({
                    "id": case["id"], "split": case["split"], "category": case["category"],
                    "threshold": threshold, "mode": mode, "hit": chosen is not None,
                    "correct": correct, "opportunity": case["intent"] is not None,
                    "policy_eligible": case["policy_eligible"],
                    "candidate_intent": SEEDS.get(chosen),
                    "score": similarity(unit[q], unit[chosen]) if chosen else None,
                })
    return result


def ratio(n, d):
    return n / d if d else None


def summarize(rows):
    summary = []
    groups = sorted({(r["split"], r["threshold"], r["mode"]) for r in rows})
    for split, threshold, mode in groups:
        selected = [r for r in rows if (r["split"], r["threshold"], r["mode"]) == (split, threshold, mode)]
        hits = sum(r["hit"] for r in selected)
        tp = sum(r["correct"] for r in selected)
        opportunities = sum(r["opportunity"] for r in selected)
        reviewed = sum(r["opportunity"] and r["policy_eligible"] for r in selected)
        reviewed_correct = sum(r["correct"] and r["policy_eligible"] for r in selected)
        summary.append({
            "split": split, "threshold": threshold, "mode": mode,
            "cases": len(selected), "hits": hits, "correct_hits": tp,
            "incorrect_hits": hits - tp,
            "unreviewed_hits": sum(r["hit"] and not r["policy_eligible"] for r in selected),
            "precision": ratio(tp, hits),
            "recall_all_labeled_opportunities": ratio(tp, opportunities),
            "recall_reviewed_opportunities": ratio(reviewed_correct, reviewed),
        })
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--model-dir", type=Path, help="Existing local SentenceTransformer model directory")
    source.add_argument("--vectors", type=Path, help="Precomputed vectors with model provenance")
    parser.add_argument("--output", type=Path, default=Path("embedding_diagnostic.json"))
    args = parser.parse_args()
    cases = load_cases()
    questions = sorted(set(SEEDS) | {c["question"] for c in cases})
    if args.model_dir:
        if not args.model_dir.is_dir():
            parser.error("Provide an existing local model directory; downloads are disabled")
        from sentence_transformers import SentenceTransformer
        model = SentenceTransformer(str(args.model_dir.resolve()), device="cpu",
                                    local_files_only=True, trust_remote_code=False)
        vectors = dict(zip(questions, model.encode(questions, convert_to_numpy=True).tolist()))
        model_name = args.model_dir.name
        provenance = "local model; not independently verified production embedding provider"
    else:
        payload = json.loads(args.vectors.read_text(encoding="utf-8"))
        model_name, vectors = payload["model"], payload["vectors"]
        if not isinstance(model_name, str) or not model_name.strip() or not isinstance(vectors, dict):
            parser.error("Vector file requires model name and vectors mapping")
        provenance = "user-supplied vectors; model provenance is not independently verified"
    rows = evaluate(cases, vectors)
    report = {
        "model": model_name,
        "provenance": provenance,
        "scope": "Offline warm-cache retrieval diagnostic; no database, production API, or billed calls",
        "limitations": [
            "Small fictional workload; not representative of production traffic.",
            "Existing regression set is not held-out; challenge queries are diagnostic, not statistically representative.",
            "Closed-policy equivalence gate is modeled; full runtime cache safety is not executed.",
            "Similarity-only mode is a comparison, never a recommendation for deployment.",
            "No production threshold is selected automatically.",
        ],
        "summary": summarize(rows),
        "rows": rows,
    }
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    print(f"Saved embedding diagnostic to {args.output}; no generation calls.")


if __name__ == "__main__":
    main()
