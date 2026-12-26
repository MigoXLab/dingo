"""Unit tests for open eval (LLM-as-Judge search result grading)."""

import json
import os
import tempfile
from unittest.mock import MagicMock, patch

import pytest

from dingo.model.llm.llm_search_result_relevance import LLMSearchResultRelevance, OpenEvalSummary, RelevanceGrade, _build_user_message, _get_system_prompt, _parse_grade_response, aggregate_grades


class TestGetSystemPrompt:
    def test_standard(self):
        prompt = _get_system_prompt("standard")
        assert "relevance score" in prompt
        assert len(prompt) < 1000

    def test_detailed(self):
        prompt = _get_system_prompt("detailed")
        assert "Perfect match" in prompt
        assert "Key scoring principles" in prompt
        assert len(prompt) > 1000

    def test_unknown_falls_back_to_standard(self):
        prompt = _get_system_prompt("unknown")
        assert prompt == _get_system_prompt("standard")


class TestBuildUserMessage:
    def test_basic(self):
        msg = _build_user_message("test query", "Result Title", "Some abstract")
        assert "test query" in msg
        assert "Result Title" in msg
        assert "Some abstract" in msg

    def test_no_abstract(self):
        msg = _build_user_message("query", "Title", "")
        assert "[no content available]" in msg

    def test_long_abstract_truncated(self):
        long_abstract = "x" * 5000
        msg = _build_user_message("query", "Title", long_abstract)
        assert "[content truncated]" in msg

    def test_expected_criteria(self):
        msg = _build_user_message("query", "Title", "abs", expected_criteria="Must mention X")
        assert "Must mention X" in msg

    def test_json_format_instruction(self):
        msg = _build_user_message("q", "t", "a")
        assert '"score"' in msg
        assert "JSON" in msg


class TestParseGradeResponse:
    def test_valid_json(self):
        response = json.dumps({
            "reasoning": "Good match",
            "query_relevance": 0.9,
            "result_quality": 0.8,
            "content_issues": False,
            "confidence": 0.95,
            "score": 0.85,
        })
        grade = _parse_grade_response(response)
        assert grade.score == 0.85
        assert grade.query_relevance == 0.9
        assert grade.result_quality == 0.8
        assert grade.content_issues is False
        assert grade.confidence == 0.95
        assert grade.reasoning == "Good match"
        assert grade.error == ""

    def test_json_with_markdown_fence(self):
        response = '```json\n{"score": 0.7, "query_relevance": 0.7, "result_quality": 0.7, "content_issues": false, "confidence": 0.8, "reasoning": "ok"}\n```'
        grade = _parse_grade_response(response)
        assert grade.score == 0.7

    def test_invalid_json(self):
        grade = _parse_grade_response("not json at all")
        assert grade.error
        assert "JSON parse failed" in grade.error

    def test_json_embedded_in_text(self):
        response = 'Here is the grade:\n{"score": 0.6, "query_relevance": 0.7, "result_quality": 0.5, "content_issues": false, "confidence": 0.8, "reasoning": "ok"}'
        grade = _parse_grade_response(response)
        assert grade.score == 0.6
        assert grade.error == ""

    def test_lenient_parse_unescaped_quotes_in_reasoning(self):
        response = (
            '{"reasoning": "The query "resilience" directly matches the result", '
            '"query_relevance": 0.95, "result_quality": 0.9, '
            '"content_issues": false, "confidence": 0.85, "score": 0.92}'
        )
        grade = _parse_grade_response(response)
        assert grade.error == ""
        assert grade.score == 0.92
        assert grade.query_relevance == 0.95
        assert grade.result_quality == 0.9
        assert grade.content_issues is False
        assert grade.confidence == 0.85

    def test_repairs_unescaped_quotes_when_reasoning_is_last(self):
        response = (
            '{"score": 0.92, "query_relevance": 0.95, "result_quality": 0.9, '
            '"content_issues": false, "confidence": 0.85, '
            '"reasoning": "The query "PBPK" directly matches"}'
        )

        grade = _parse_grade_response(response)

        assert grade.error == ""
        assert grade.score == 0.92
        assert grade.reasoning == 'The query "PBPK" directly matches'

    def test_lenient_parse_when_reasoning_is_last(self):
        response = '{"score": 0.7, "query_relevance": 0.8, "broken": ???, "reasoning": "final reason"}'

        grade = _parse_grade_response(response)

        assert grade.error == ""
        assert grade.score == 0.7
        assert grade.query_relevance == 0.8
        assert grade.reasoning == "final reason"

    def test_missing_fields_default_to_zero(self):
        grade = _parse_grade_response('{"score": 0.5}')
        assert grade.score == 0.5
        assert grade.query_relevance == 0.0
        assert grade.content_issues is False


class TestRelevanceGrade:
    def test_to_dict_no_error(self):
        grade = RelevanceGrade(score=0.8, reasoning="good")
        d = grade.to_dict()
        assert d["score"] == 0.8
        assert "error" not in d

    def test_to_dict_with_error(self):
        grade = RelevanceGrade(error="timeout")
        d = grade.to_dict()
        assert d["error"] == "timeout"


class TestAggregateGrades:
    def test_empty(self):
        summary = aggregate_grades([])
        assert summary.graded_pairs == 0
        assert summary.mean_score == 0.0

    def test_all_errors(self):
        grades = [RelevanceGrade(error="err1"), RelevanceGrade(error="err2")]
        summary = aggregate_grades(grades)
        assert summary.graded_pairs == 2
        assert summary.error_count == 2
        assert summary.mean_score == 0.0

    def test_normal_aggregation(self):
        grades = [
            RelevanceGrade(score=0.8, query_relevance=0.9, result_quality=0.7, confidence=0.95),
            RelevanceGrade(score=0.6, query_relevance=0.7, result_quality=0.5, confidence=0.85),
        ]
        summary = aggregate_grades(grades, method="mean")
        assert summary.mean_score == pytest.approx(0.7, abs=0.01)
        assert summary.median_score == pytest.approx(0.7, abs=0.01)
        assert summary.mean_query_relevance == pytest.approx(0.8, abs=0.01)
        assert summary.graded_pairs == 2
        assert summary.error_count == 0

    def test_mixed_valid_and_error(self):
        grades = [
            RelevanceGrade(score=0.9, query_relevance=0.9, result_quality=0.9, confidence=1.0),
            RelevanceGrade(error="api_error"),
        ]
        summary = aggregate_grades(grades)
        assert summary.mean_score == pytest.approx(0.9, abs=0.01)
        assert summary.graded_pairs == 2
        assert summary.error_count == 1

    def test_content_issues_rate(self):
        grades = [
            RelevanceGrade(score=0.5, content_issues=True, confidence=0.5),
            RelevanceGrade(score=0.5, content_issues=False, confidence=0.5),
            RelevanceGrade(score=0.5, content_issues=True, confidence=0.5),
        ]
        summary = aggregate_grades(grades)
        assert summary.content_issues_rate == pytest.approx(2 / 3, abs=0.01)


class TestOpenEvalSummary:
    def test_to_dict_keys(self):
        summary = OpenEvalSummary(mean_score=0.75, graded_pairs=10)
        d = summary.to_dict()
        assert "open_eval_mean_score" in d
        assert "open_eval_median_score" in d
        assert "open_eval_graded_pairs" in d
        assert d["open_eval_graded_pairs"] == 10


class TestLLMSearchResultRelevanceGrader:
    def test_grade_with_mocked_client(self):
        grader = LLMSearchResultRelevance(
            model="test-model",
            api_key="test-key",
            api_url="http://test",
        )

        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = json.dumps({
            "reasoning": "Highly relevant",
            "query_relevance": 0.95,
            "result_quality": 0.9,
            "content_issues": False,
            "confidence": 0.98,
            "score": 0.92,
        })

        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = mock_response
        grader._client = mock_client

        grade = grader.grade(
            query="machine learning papers",
            title="Deep Learning Review",
            abstract="A comprehensive review of deep learning...",
        )

        assert grade.score == 0.92
        assert grade.query_relevance == 0.95
        assert grade.error == ""
        mock_client.chat.completions.create.assert_called_once()

    def test_grade_handles_api_error(self):
        grader = LLMSearchResultRelevance(
            model="test-model", api_key="test-key",
        )
        mock_client = MagicMock()
        mock_client.chat.completions.create.side_effect = Exception("API down")
        grader._client = mock_client

        grade = grader.grade(query="test", title="test")
        assert grade.error
        assert "API down" in grade.error


class TestRetrievalExecutorOpenEval:
    """Integration test for _run_open_eval on synthetic traces."""

    def test_run_open_eval_on_traces(self):
        from dingo.config.input_args import OpenEvalArgs
        from dingo.exec.retrieval import RetrievalExecutor

        traces = [
            {
                "task": "TestTask",
                "queries": [
                    {
                        "qid": "q1",
                        "query_text": "What is transformers?",
                        "top_api_results": [
                            {"rank": 1, "title": "Attention Is All You Need", "abstract": "We propose a new model...", "score": 0.9},
                            {"rank": 2, "title": "BERT paper", "abstract": "BERT is a...", "score": 0.8},
                        ],
                    },
                ],
            },
        ]

        oe_args = OpenEvalArgs(
            enabled=True,
            model="test-model",
            key="test-key",
            top_k=2,
        )

        mock_grade = RelevanceGrade(
            score=0.85, query_relevance=0.9, result_quality=0.8,
            confidence=0.95, reasoning="good",
        )

        with patch.object(LLMSearchResultRelevance, "grade", return_value=mock_grade):
            metrics = RetrievalExecutor._run_open_eval(
                traces, oe_args, ["TestTask"],
            )

        assert "TestTask" in metrics
        assert metrics["TestTask"]["open_eval_mean_score"] == pytest.approx(0.85, abs=0.01)
        assert metrics["TestTask"]["open_eval_graded_pairs"] == 2

        assert traces[0]["queries"][0]["top_api_results"][0]["llm_grade"]["score"] == 0.85


class TestStandaloneOpenEval:
    """Test standalone open eval with query file."""

    def test_execute_standalone(self):
        from dingo.config.input_args import InputArgs, OpenEvalArgs, RetrievalArgs
        from dingo.exec.retrieval import RetrievalExecutor
        from dingo.retrieval.search_client import PaperResult, SearchResponse

        queries = [
            {"query": "machine learning basics"},
            {"query": "neural network architectures"},
        ]

        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".jsonl", delete=False
        ) as f:
            for q in queries:
                f.write(json.dumps(q) + "\n")
            queries_path = f.name

        with tempfile.TemporaryDirectory() as tmpdir:
            try:
                ra = RetrievalArgs(
                    backend="agentic",
                    api_url="http://test",
                    api_token="test-token",
                    limit=5,
                    open_eval=OpenEvalArgs(
                        enabled=True,
                        model="test-model",
                        key="test-key",
                        top_k=2,
                    ),
                    input_queries=queries_path,
                )
                input_args = InputArgs(
                    task_name="test_open_eval",
                    input_path="__open_eval__",
                    output_path=tmpdir,
                    executor={"retrieval": ra.model_dump()},
                )
                executor = RetrievalExecutor(input_args)

                mock_response = SearchResponse(
                    query="test",
                    results=[
                        PaperResult(paper_id="p1", title="ML Intro", abstract="Intro to ML..."),
                        PaperResult(paper_id="p2", title="DL Primer", abstract="Deep learning..."),
                    ],
                    response_time_ms=100.0,
                    status_code=200,
                )
                mock_grade = RelevanceGrade(
                    score=0.78, query_relevance=0.8, result_quality=0.75,
                    confidence=0.9, reasoning="relevant",
                )

                with patch(
                    "dingo.exec.retrieval.create_client"
                ) as mock_create:
                    mock_client = MagicMock()
                    mock_client.search.return_value = mock_response
                    mock_create.return_value = mock_client

                    with patch.object(
                        LLMSearchResultRelevance, "grade", return_value=mock_grade
                    ):
                        summary = executor.execute()

                assert summary.score == pytest.approx(0.78, abs=0.01)
                assert summary.total == 2

                summary_path = os.path.join(summary.output_path, "summary.json")
                assert os.path.exists(summary_path)
                with open(summary_path) as sf:
                    saved = json.load(sf)
                assert saved["config"]["mode"] == "standalone_open_eval"

            finally:
                os.unlink(queries_path)


class TestStandaloneOpenEvalFailures:
    """Failed searches and failed judge calls are not grades."""

    @staticmethod
    def _run(tmp_path, monkeypatch, plan, **open_eval):
        """Run ``plan``: one SearchResponse, exception or list of grades per query."""
        from dingo.config.input_args import InputArgs
        from dingo.exec import retrieval as retrieval_module
        from dingo.retrieval.search_client import PaperResult, SearchResponse

        class FakeClient:
            def search(self, query, limit=100):
                step = plan[query]
                if isinstance(step, Exception):
                    raise step
                if isinstance(step, SearchResponse):
                    return step
                return SearchResponse(
                    query=query,
                    results=[PaperResult(paper_id=str(i), title=str(i)) for i in range(len(step))],
                    response_time_ms=1.0, status_code=200,
                )

        def fake_grade(self, query, title="", **kwargs):
            step = plan[query]
            value = step[int(title)] if isinstance(step, list) else 0.6
            if value is None:
                return RelevanceGrade(error="judge down")
            return RelevanceGrade(score=value, confidence=1.0)

        monkeypatch.setattr(retrieval_module, "create_client", lambda *a, **k: FakeClient())
        monkeypatch.setattr(LLMSearchResultRelevance, "grade", fake_grade)

        queries = tmp_path / "mine.jsonl"
        queries.write_text("".join(json.dumps({"query": q}) + "\n" for q in plan), encoding="utf-8")
        summary = retrieval_module.RetrievalExecutor(InputArgs(
            input_path="__open_eval__",
            output_path=str(tmp_path / "out"),
            executor={"retrieval": {
                "backend": "agentic",
                "input_queries": str(queries),
                "open_eval": {"enabled": True, "model": "m", "key": "k", "top_k": 5, **open_eval},
            }},
        )).execute()

        def load(name):
            with open(os.path.join(summary.output_path, name), encoding="utf-8") as f:
                return json.load(f)

        trace = load("detailed_results.json")["search_traces"][0]
        saved = load("summary.json")
        assert saved["metrics"] == summary.metrics_score_stats
        assert saved["score"] == summary.score
        assert trace["total_queries"] == summary.total == len(trace["queries"])
        return summary, saved["metrics"]["mine"], trace

    @staticmethod
    def _failed(error="HTTP 429: Too Many Requests", status_code=429, results=()):
        from dingo.retrieval.search_client import SearchResponse
        return SearchResponse(
            query="q", results=list(results), response_time_ms=1.0,
            status_code=status_code, error=error,
        )

    def test_four_of_ten_searches_fail(self, tmp_path, monkeypatch):
        plan = {f"ok{i}": [0.8] * 5 for i in range(6)}
        plan.update({f"bad{i}": self._failed() for i in range(4)})
        summary, metrics, trace = self._run(tmp_path, monkeypatch, plan)

        assert summary.score == pytest.approx(0.8)
        assert summary.total == 10
        assert trace["errors"] == 4
        assert metrics["open_eval_total_queries"] == 10
        assert metrics["open_eval_graded_queries"] == 6
        assert metrics["open_eval_search_error_count"] == 4
        assert metrics["open_eval_empty_search_count"] == 0
        assert metrics["open_eval_graded_pairs"] == 30
        assert metrics["open_eval_error_count"] == 0  # judge calls, not searches
        assert [q["open_eval_mean_score"] for q in trace["queries"]] == [0.8] * 6 + [None] * 4
        assert [q["error"] for q in trace["queries"]] == [None] * 6 + ["HTTP 429: Too Many Requests"] * 4
        assert [q["status_code"] for q in trace["queries"]] == [200] * 6 + [429] * 4

    def test_mean_stays_over_graded_pairs(self, tmp_path, monkeypatch):
        # Pairs: (1.0 + 0.4 + 0.1 + 0.3) / 4 = 0.45; the mean of query means would be 0.63333.
        # Median of the four pairs: (0.3 + 0.4) / 2 = 0.35.
        plan = {
            "one": [1.0],
            "three": [0.4, None, 0.1, 0.3],
            "failed": self._failed(),
            "empty": [],
        }
        summary, metrics, trace = self._run(tmp_path, monkeypatch, plan)
        assert summary.score == pytest.approx(0.45)
        assert metrics["open_eval_mean_score"] == pytest.approx(0.45)
        assert metrics["open_eval_median_score"] == pytest.approx(0.35)
        assert metrics["open_eval_graded_pairs"] == 5
        assert metrics["open_eval_error_count"] == 1
        assert trace["queries"][1]["open_eval_mean_score"] == pytest.approx(0.26667)

        median, _, _ = self._run(tmp_path, monkeypatch, plan, aggregate="median")
        assert median.score == pytest.approx(0.35)

    def test_empty_search_is_counted_and_keeps_its_zero(self, tmp_path, monkeypatch):
        summary, metrics, trace = self._run(tmp_path, monkeypatch, {"hit": [0.9], "none": []})
        assert summary.score == pytest.approx(0.9)
        assert trace["errors"] == 0
        assert trace["queries"][1]["error"] is None
        assert trace["queries"][1]["open_eval_mean_score"] == 0.0
        assert metrics["open_eval_empty_search_count"] == 1
        assert metrics["open_eval_graded_queries"] == 1
        assert metrics["open_eval_search_error_count"] == 0

    def test_query_without_a_judge_reply_has_no_mean(self, tmp_path, monkeypatch):
        plan = {"judged": [0.0, 0.0], "unjudged": [None, None]}
        _, metrics, trace = self._run(tmp_path, monkeypatch, plan)
        assert [q["open_eval_mean_score"] for q in trace["queries"]] == [0.0, None]
        assert trace["queries"][1]["error"] is None
        assert trace["errors"] == 0
        assert metrics["open_eval_graded_queries"] == 1
        assert metrics["open_eval_error_count"] == 2
        assert metrics["open_eval_empty_search_count"] == 0

    def test_every_search_fails(self, tmp_path, monkeypatch):
        plan = {q: self._failed("no key", 0) for q in ("a", "b")}
        summary, metrics, trace = self._run(tmp_path, monkeypatch, plan)
        assert summary.score == 0.0
        assert trace["errors"] == metrics["open_eval_search_error_count"] == 2
        assert [q["error"] for q in trace["queries"]] == ["no key"] * 2
        assert metrics["open_eval_graded_queries"] == 0
        assert [q["open_eval_mean_score"] for q in trace["queries"]] == [None, None]

    def test_raised_error_stays_in_the_details(self, tmp_path, monkeypatch):
        plan = {"a": [0.5], "b": RuntimeError("boom"), "c": TimeoutError()}
        summary, metrics, trace = self._run(tmp_path, monkeypatch, plan)
        assert summary.total == 3
        assert [q["qid"] for q in trace["queries"]] == ["0", "1", "2"]
        assert [q["error"] for q in trace["queries"]] == [None, "RuntimeError: boom", "TimeoutError: "]
        assert [q["open_eval_mean_score"] for q in trace["queries"]] == [0.5, None, None]
        assert trace["errors"] == metrics["open_eval_search_error_count"] == 2

    @pytest.mark.parametrize("message", ["", None])
    @pytest.mark.parametrize("status_code, error, errors, mean", [
        (0, "search got no usable response", 1, None),
        (400, "search failed (status 400)", 1, None),
        (503, "search failed (status 503)", 1, None),
        (200, None, 0, 0.0),
    ])
    def test_no_error_message(self, tmp_path, monkeypatch, message, status_code, error, errors, mean):
        _, _, trace = self._run(tmp_path, monkeypatch, {"q": self._failed(message, status_code)})
        assert trace["errors"] == errors
        assert trace["queries"][0]["error"] == error
        assert trace["queries"][0]["open_eval_mean_score"] == mean

    def test_results_before_the_error_are_still_graded(self, tmp_path, monkeypatch):
        from dingo.retrieval.search_client import PaperResult
        partial = self._failed(results=[PaperResult(paper_id="p", title="p")])
        summary, metrics, trace = self._run(tmp_path, monkeypatch, {"q": partial})
        assert summary.score == pytest.approx(0.6)
        assert trace["queries"][0]["open_eval_mean_score"] == pytest.approx(0.6)
        assert trace["queries"][0]["error"] == "HTTP 429: Too Many Requests"
        assert trace["errors"] == metrics["open_eval_search_error_count"] == 1
        assert metrics["open_eval_graded_queries"] == 1

    @pytest.mark.parametrize("raised", [False, True])
    @pytest.mark.parametrize("message, saved", [
        ("HTTPSConnectionPool(host='h.org', port=443): Max retries exceeded with url: "
         "/works?search=a+b&api_key=S3CRET&per_page=5 (Caused by ConnectTimeoutError('timed out'))",
         "HTTPSConnectionPool(host='h.org', port=443): Max retries exceeded with url: "
         "/works?[redacted] (Caused by ConnectTimeoutError('timed out'))"),
        ("Invalid URL 'h.org/search?api_key=S3CRET': No scheme supplied",
         "Invalid URL 'h.org/search?[redacted]': No scheme supplied"),
        ("Invalid leading whitespace, reserved character(s), or return character(s) in header value: 'Bearer S3CRET\\n'",
         "Invalid leading whitespace, reserved character(s), or return character(s) in header value: [redacted]"),
        ("Expecting value: line 1 column 1 (char 0)", "Expecting value: line 1 column 1 (char 0)"),
        ("Which index? None is configured", "Which index? None is configured"),
    ])
    def test_reason_is_logged_and_saved_without_the_key(self, tmp_path, monkeypatch, caplog, raised, message, saved):
        step = RuntimeError(message) if raised else self._failed(message, 0)
        with caplog.at_level("WARNING"):
            summary, _, trace = self._run(tmp_path, monkeypatch, {"q": step})
        saved = f"RuntimeError: {saved}" if raised else saved
        assert trace["queries"][0]["error"] == saved
        assert f"Search failed for query 0: {saved}" in caplog.messages
        assert "S3CRET" not in caplog.text
        for name in os.listdir(summary.output_path):
            with open(os.path.join(summary.output_path, name), encoding="utf-8") as f:
                assert "S3CRET" not in f.read()


def test_cli_json_prints_the_open_eval_scores(tmp_path, monkeypatch, capsys):
    """``dingo eval-retrieval --json``: two graded queries and one failed search."""
    import sys

    from dingo.exec import retrieval as retrieval_module
    from dingo.retrieval.search_client import PaperResult, SearchResponse
    from dingo.run import cli

    class FakeClient:
        def search(self, query, limit=100):
            if query == "down":
                raise RuntimeError("search down")
            return SearchResponse(
                query=query, results=[PaperResult(paper_id="1", title=query)],
                response_time_ms=1.0, status_code=200,
            )

    monkeypatch.setattr(retrieval_module, "create_client", lambda *a, **k: FakeClient())
    monkeypatch.setattr(
        LLMSearchResultRelevance, "grade",
        lambda self, query, **kwargs: RelevanceGrade(score={"good": 0.8, "poor": 0.4}[query], confidence=1.0),
    )
    queries = tmp_path / "mine.jsonl"
    queries.write_text(
        "".join(json.dumps({"query": q}) + "\n" for q in ("good", "poor", "down")), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [
        "dingo", "eval-retrieval", "--backend", "agentic", "--input-queries", str(queries),
        "--open-eval", "--open-eval-model", "m", "--open-eval-key", "secret-key",
        "--api-token", "secret-token", "--output", str(tmp_path / "out"), "--json",
    ])

    cli.main()

    out = capsys.readouterr().out
    printed = json.loads(out)
    (scores,) = printed["metrics_score"].values()
    assert printed["score"] == pytest.approx(0.6)
    assert scores["summary"]["open_eval_graded_queries"] == 2
    assert scores["summary"]["open_eval_search_error_count"] == 1
    assert "overall_average" not in scores  # a score and an error count have no common average
    assert "secret" not in out
