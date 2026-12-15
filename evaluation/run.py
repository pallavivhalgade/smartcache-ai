"""CLI has no live-provider mode; all evaluation calls are deterministically mocked."""

import argparse
import json
from pathlib import Path

from evaluation.postgres import IsolatedPostgres
from evaluation.report import render
from evaluation.runner import run_evaluation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output", default="evaluation/results.json")
    parser.add_argument("--report", default="EVALUATION_REPORT.md")
    args = parser.parse_args()
    if not 1 <= args.repeats <= 10:
        parser.error("repeats must be 1–10")
    with IsolatedPostgres() as database:
        results = run_evaluation(database.engine, repeats=args.repeats, outage=database.outage,
                                 progress=lambda message: print(message, flush=True))
    Path(args.output).write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    Path(args.report).write_text(render(results), encoding="utf-8")
    print("Saved mocked-provider evaluation results and report; no live API calls.")


if __name__ == "__main__":
    main()
