"""Regression gate for both independently authored case sets."""
import asyncio
from evaluation.commerce_benchmark import run
import pytest

@pytest.mark.parametrize("dataset,total",[("commerce_cases.tsv",300),("commerce_holdout.tsv",40)])
def test_retail_evaluation(dataset,total):
    report=asyncio.run(run(dataset))
    assert report["total"]==total
    assert report["failed"]==0,report["failures"]
    assert report["semantic"]["false_positive"]==0

def test_warm_cache_concurrent_burst():
    from evaluation.commerce_load import run
    result=asyncio.run(run())
    assert result["passed"]==result["requests"]==120
    assert result["real_provider_calls"]==0
