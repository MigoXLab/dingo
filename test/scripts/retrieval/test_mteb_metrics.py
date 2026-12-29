"""MTEB result aggregation without the optional benchmark dependency."""

from types import SimpleNamespace

import pytest

from dingo.config import InputArgs
from dingo.exec.retrieval import RetrievalExecutor


@pytest.mark.parametrize("reverse", [False, True])
def test_average_mteb_metrics_across_subsets_and_splits(reverse):
    executor = RetrievalExecutor(InputArgs(input_path="Example", executor={"retrieval": {"backend": "openalex"}}))
    subsets = [
        {"hf_subset": "en", "main_score": 0.2, "ndcg_at_10": 0.2, "recall_at_5": 0.0},
        {"hf_subset": "fr", "main_score": 0.8, "ndcg_at_10": 0.8, "recall_at_5": 0.5},
    ]
    if reverse:
        subsets.reverse()
    scores = {
        "test": subsets,
        "dev": [{"hf_subset": "en", "main_score": 0.8, "ndcg_at_10": 0.8, "mrr_at_10": 0.123456}],
    }
    result = SimpleNamespace(task_results=[SimpleNamespace(scores=scores)])

    assert executor._extract_metrics(result) == {
        "main_score": 0.6,
        "ndcg_at_10": 0.6,
        "recall_at_5": 0.25,
        "mrr_at_10": 0.12346,
    }
