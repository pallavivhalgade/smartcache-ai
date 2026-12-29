import unittest
from evaluation.embedding_benchmark import SEEDS, evaluate, load_cases, summarize


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.cases = load_cases()
        # Artificial vectors deliberately make worn and unworn nearly identical.
        # These are test fixtures, not measured model embeddings.
        self.vectors = {q: (1, 0, 0) for q in SEEDS}
        for case in self.cases:
            self.vectors[case["question"]] = (1, 0, 0)

    def test_guard_blocks_unreviewed_queries(self):
        rows = evaluate(self.cases, self.vectors, (0.95,))
        guarded = [r for r in rows if r["mode"] == "reviewed_policy"]
        self.assertTrue(any(r["hit"] for r in guarded))
        self.assertFalse(any(r["hit"] for r in guarded if not r["policy_eligible"]))
        self.assertFalse(any(r["hit"] and not r["correct"] for r in guarded))
        self.assertTrue(any(r["hit"] and not r["correct"] for r in rows if r["mode"] == "similarity_only"))

    def test_exact_seeds_excluded(self):
        rows = evaluate(self.cases, self.vectors, (0.95,))
        self.assertFalse(any(r["id"].startswith(("faq-", "repeat-")) for r in rows))

    def test_invalid_vectors_rejected(self):
        self.vectors[next(iter(SEEDS))] = (0, 0, 0)
        with self.assertRaises(ValueError):
            evaluate(self.cases, self.vectors)

    def test_no_hits_has_undefined_precision(self):
        for case in self.cases:
            if case["question"] not in SEEDS:
                self.vectors[case["question"]] = (0, 1, 0)
        results = summarize(evaluate(self.cases, self.vectors, (0.95,)))
        self.assertTrue(all(row["precision"] is None for row in results))


if __name__ == "__main__":
    unittest.main()
