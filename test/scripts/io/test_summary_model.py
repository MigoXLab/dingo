"""
单元测试: SummaryModel 的指标分数统计功能

测试场景:
1. 添加分数并计算统计信息
2. 没有分数时的行为
3. 单个分数的统计
4. 多个指标的统计
5. to_dict() 输出格式
"""

import statistics

import pytest

from dingo.config import InputArgs
from dingo.io.output.eval_detail import TokenUsage
from dingo.io.output.summary_model import SummaryModel


class TestSummaryModel:
    """测试 SummaryModel 的指标分数统计功能"""

    def test_result_save_raw_defaults_to_true(self):
        assert InputArgs().executor.result_save.raw is True

    def test_label_stats_expand_paths_and_deduplicate_per_sample(self):
        summary = SummaryModel(total=2)

        summary.add_label_sample(
            "content",
            [
                "Completeness.Table_Header_Corruption",
                "Completeness.Table_Cell_Corruption",
                "QUALITY_GOOD",
            ],
        )
        summary.add_label_sample(
            "content",
            [
                "Completeness.Table_Header_Corruption",
                "QUALITY_BAD_EFFECTIVENESS.RuleColonEnd",
            ],
        )
        summary.calculate_label_stats_ratios()

        stats = {
            item.label: item
            for item in summary.label_stats["content"]
        }
        assert stats["Completeness"].sample_count == 2
        assert stats["Completeness"].sample_ratio == 1.0
        assert stats["Completeness.Table_Header_Corruption"].sample_count == 2
        assert stats["Completeness.Table_Cell_Corruption"].sample_count == 1
        assert stats["QUALITY_GOOD"].sample_count == 1
        assert stats["QUALITY_BAD_EFFECTIVENESS"].sample_count == 1
        assert (
            stats["QUALITY_BAD_EFFECTIVENESS.RuleColonEnd"].sample_count
            == 1
        )
        assert "Effectiveness" not in stats

        serialized = summary.to_dict()["label_stats"]["content"]
        assert [item["label"] for item in serialized] == sorted(stats)

    def test_input_args_are_serialized(self):
        input_args = InputArgs(**{
            "input_path": "data.jsonl",
            "evaluator": [{
                "fields": {"content": "content"},
                "evals": [{
                    "name": "LLMTextQualityV7",
                    "config": {
                        "model": "test-model",
                        "key": "secret-key",
                        "api_url": "https://example.com/v1",
                    },
                }],
            }],
        })

        summary = SummaryModel(input_args=input_args.to_dict())

        serialized = summary.to_dict()["input_args"]
        assert serialized["input_path"] == "data.jsonl"
        assert serialized["evaluator"][0]["evals"][0]["config"]["model"] == "test-model"
        assert "key" not in serialized["evaluator"][0]["evals"][0]["config"]

    def test_input_args_to_dict_recursively_excludes_fields(self):
        input_args = InputArgs(**{
            "dataset": {
                "s3_config": {
                    "s3_ak": "access-key",
                    "s3_sk": "secret-key",
                    "s3_endpoint_url": "https://s3.amazonaws.com",
                    "s3_addressing_style": "path",
                },
                "sql_config": {
                    "username": "test-user",
                    "password": "secret-password",
                },
            },
            "executor": {
                "retrieval": {
                    "api_token": "secret-token",
                },
            },
            "evaluator": [{
                "fields": {"content": "content"},
                "evals": [{
                    "name": "LLMTextQualityV7",
                    "config": {
                        "model": "test-model",
                        "key": "secret-key",
                        "tool_config": {
                            "API_KEY": "secret-tool-key",
                        },
                        "new_config_field": "not-approved-yet",
                    },
                }],
            }],
        })

        serialized = input_args.to_dict()
        config = serialized["evaluator"][0]["evals"][0]["config"]

        assert "s3_ak" not in serialized["dataset"]["s3_config"]
        assert "s3_sk" not in serialized["dataset"]["s3_config"]
        assert serialized["dataset"]["s3_config"]["s3_addressing_style"] == "path"
        assert "password" not in serialized["dataset"]["sql_config"]
        assert serialized["dataset"]["sql_config"]["username"] == "test-user"
        assert "api_token" not in serialized["executor"]["retrieval"]
        assert "key" not in config
        assert "tool_config" not in config
        assert "new_config_field" not in config
        assert config["model"] == "test-model"

    def test_add_metric_score_single(self):
        """测试添加单个指标的多个分数"""
        summary = SummaryModel(
            task_name="test_task",
            task_id="test_001"
        )

        # 添加分数
        summary.add_metric_score("field1", "TestMetric1", 8.5)
        summary.add_metric_score("field1", "TestMetric1", 9.0)
        summary.add_metric_score("field1", "TestMetric1", 7.5)

        # 验证分数已添加
        assert "field1" in summary.metrics_score_stats
        assert "TestMetric1" in summary.metrics_score_stats["field1"]
        assert summary.metrics_score_stats["field1"]["TestMetric1"]["score_count"] == 3
        assert summary.metrics_score_stats["field1"]["TestMetric1"]["score_min"] == 7.5
        assert summary.metrics_score_stats["field1"]["TestMetric1"]["score_max"] == 9.0

    def test_metric_score_stats_do_not_grow_with_the_scores(self):
        """The summary is copied after every batch, so it must not hold every score"""
        summary = SummaryModel()
        summary.add_metric_score("field1", "TestMetric", 1.0)
        size = len(str(summary.metrics_score_stats))
        for _ in range(1000):
            summary.add_metric_score("field1", "TestMetric", 1.0)

        assert summary.metrics_score_stats["field1"]["TestMetric"]["score_count"] == 1001
        assert len(str(summary.metrics_score_stats)) < size + 20

    @pytest.mark.parametrize("scores", [
        [9.0, 8.0, 1.0, 10.0, 0.0, 3.0],
        [0.0, 0.0, 0.0],
        [-2.5, 4.0, -7.25],
        # A large offset with a small spread, where a plain sum of squares loses the spread
        [1e9 + 4, 1e9 + 7, 1e9 + 13, 1e9 + 16],
    ])
    def test_metric_score_stats_match_the_statistics_module(self, scores):
        summary = SummaryModel()
        for score in scores:
            summary.add_metric_score("field1", "TestMetric", score)
        summary.calculate_metrics_score_averages()

        assert summary.metrics_score_stats["field1"]["TestMetric"] == {
            "score_average": round(statistics.mean(scores), 2),
            "score_count": len(scores),
            "score_min": min(scores),
            "score_max": max(scores),
            "score_std_dev": round(statistics.pstdev(scores), 2),
        }

    def test_add_metric_score_multiple_metrics(self):
        """测试添加多个指标的分数"""
        summary = SummaryModel(
            task_name="test_task",
            task_id="test_002"
        )

        # 添加不同指标的分数
        summary.add_metric_score("field1", "Metric1", 8.0)
        summary.add_metric_score("field1", "Metric2", 7.0)
        summary.add_metric_score("field1", "Metric1", 9.0)
        summary.add_metric_score("field1", "Metric2", 6.5)

        # 验证分数已正确分类
        assert "field1" in summary.metrics_score_stats
        assert len(summary.metrics_score_stats["field1"]) == 2
        assert summary.metrics_score_stats["field1"]["Metric1"]["score_count"] == 2
        assert summary.metrics_score_stats["field1"]["Metric2"]["score_count"] == 2

    def test_calculate_metrics_score_averages(self):
        """测试计算指标分数的平均值、最小值、最大值、标准差"""
        summary = SummaryModel(
            task_name="test_task",
            task_id="test_003"
        )

        # 添加分数
        summary.add_metric_score("field1", "TestMetric", 8.0)
        summary.add_metric_score("field1", "TestMetric", 9.0)
        summary.add_metric_score("field1", "TestMetric", 7.0)

        # 计算统计值
        summary.calculate_metrics_score_averages()

        # 验证统计结果
        stats = summary.metrics_score_stats["field1"]["TestMetric"]
        assert stats["score_average"] == 8.0
        assert stats["score_min"] == 7.0
        assert stats["score_max"] == 9.0
        assert stats["score_count"] == 3
        assert "score_std_dev" in stats
        assert stats["score_std_dev"] > 0
        # 验证中间累计值已被删除
        assert "score_sum" not in stats
        assert "squared_deviations" not in stats

    def test_calculate_metrics_score_averages_single_score(self):
        """测试只有一个分数时的统计（不应该有 score_std_dev）"""
        summary = SummaryModel(
            task_name="test_task",
            task_id="test_004"
        )

        # 只添加一个分数
        summary.add_metric_score("field1", "TestMetric", 8.5)

        # 计算统计值
        summary.calculate_metrics_score_averages()

        # 验证统计结果
        stats = summary.metrics_score_stats["field1"]["TestMetric"]
        assert stats["score_average"] == 8.5
        assert stats["score_min"] == 8.5
        assert stats["score_max"] == 8.5
        assert stats["score_count"] == 1
        # 单个分数不应该计算标准差
        assert "score_std_dev" not in stats

    def test_get_metrics_score_summary(self):
        """测试获取指标分数汇总"""
        summary = SummaryModel(
            task_name="test_task",
            task_id="test_005"
        )

        # 添加多个指标的分数
        summary.add_metric_score("field1", "Metric1", 8.0)
        summary.add_metric_score("field1", "Metric1", 9.0)
        summary.add_metric_score("field1", "Metric2", 7.0)
        summary.add_metric_score("field1", "Metric2", 6.0)

        # 计算统计值
        summary.calculate_metrics_score_averages()

        # 获取汇总
        score_summary = summary.get_metrics_score_summary("field1")

        # 验证汇总结果
        assert len(score_summary) == 2
        assert score_summary["Metric1"] == 8.5
        assert score_summary["Metric2"] == 6.5

    def test_get_metrics_score_overall_average(self):
        """测试计算总平均分"""
        summary = SummaryModel(
            task_name="test_task",
            task_id="test_006"
        )

        # 添加多个指标的分数
        summary.add_metric_score("field1", "Metric1", 8.0)
        summary.add_metric_score("field1", "Metric1", 9.0)
        summary.add_metric_score("field1", "Metric2", 7.0)
        summary.add_metric_score("field1", "Metric2", 5.0)

        # 计算统计值
        summary.calculate_metrics_score_averages()

        # 获取总平均分
        overall_avg = summary.get_metrics_score_overall_average("field1")

        # 验证：(8.5 + 6.0) / 2 = 7.25
        assert overall_avg == 7.25

    def test_get_metrics_score_overall_average_empty(self):
        """测试没有分数时的总平均分"""
        summary = SummaryModel(
            task_name="test_task",
            task_id="test_007"
        )

        # 没有添加分数
        overall_avg = summary.get_metrics_score_overall_average("field1")

        # 验证：应该返回 0.0
        assert overall_avg == 0.0

    def test_to_dict_with_scores(self):
        """测试 to_dict() 在有分数时的输出"""
        summary = SummaryModel(
            task_name="test_task",
            task_id="test_008",
            total=10,
            num_good=8,
            num_bad=2
        )

        # 添加分数
        summary.add_metric_score("field1", "Metric1", 8.0)
        summary.add_metric_score("field1", "Metric1", 9.0)

        # 计算统计值
        summary.calculate_metrics_score_averages()

        # 转换为字典
        result = summary.to_dict()

        # 验证基本字段
        assert result["task_name"] == "test_task"
        assert result["task_id"] == "test_008"
        assert result["total"] == 10

        # 验证分数统计字段（层级结构）
        assert "metrics_score" in result
        assert "field1" in result["metrics_score"]
        assert "stats" in result["metrics_score"]["field1"]
        assert "summary" in result["metrics_score"]["field1"]
        assert "overall_average" in result["metrics_score"]["field1"]

        # 验证分数统计内容
        assert "Metric1" in result["metrics_score"]["field1"]["stats"]
        assert result["metrics_score"]["field1"]["stats"]["Metric1"]["score_average"] == 8.5
        assert result["metrics_score"]["field1"]["summary"]["Metric1"] == 8.5
        assert result["metrics_score"]["field1"]["overall_average"] == 8.5

    def test_to_dict_with_plain_values(self):
        """Retrieval evaluations store final values, not score statistics."""
        summary = SummaryModel()
        summary.add_metric_score("field1", "Metric1", 8.0)
        summary.add_metric_score("field1", "Metric2", 5.0)
        summary.calculate_metrics_score_averages()
        summary.metrics_score_stats["retrieval"] = {
            "ndcg_at_10": 0.61, "errors": 3, "groups": {"a": {"ndcg_at_10": 0.5}},
        }

        scores = summary.to_dict()["metrics_score"]

        assert scores["retrieval"] == {
            "stats": {"ndcg_at_10": 0.61, "errors": 3, "groups": {"a": {"ndcg_at_10": 0.5}}},
            "summary": {"ndcg_at_10": 0.61, "errors": 3},
        }
        assert scores["field1"]["summary"] == {"Metric1": 8.0, "Metric2": 5.0}
        assert scores["field1"]["overall_average"] == 6.5
        assert summary.get_metrics_score_overall_average("retrieval") == 0.0

    def test_to_dict_without_scores(self):
        """测试 to_dict() 在没有分数时的输出"""
        summary = SummaryModel(
            task_name="test_task",
            task_id="test_009",
            total=10,
            num_good=8,
            num_bad=2
        )

        # 不添加任何分数
        # 转换为字典
        result = summary.to_dict()

        # 验证基本字段
        assert result["task_name"] == "test_task"
        assert result["task_id"] == "test_009"
        assert result["total"] == 10

        # 验证没有分数统计字段
        assert "metrics_score" not in result

    def test_to_dict_sorts_type_mappings_by_key(self):
        summary = SummaryModel(
            type_count={
                "response": {"Similarity.Duplication": 2},
                "content": {
                    "Security.Prohibition": 1,
                    "Completeness.Formula_Missing": 3,
                    "Effectiveness.Words_Stuck": 2,
                },
            },
            type_ratio={
                "response": {"Similarity.Duplication": 0.2},
                "content": {
                    "Security.Prohibition": 0.1,
                    "Completeness.Formula_Missing": 0.3,
                    "Effectiveness.Words_Stuck": 0.2,
                },
            },
        )

        result = summary.to_dict()

        assert list(result["type_count"]) == ["content", "response"]
        assert list(result["type_count"]["content"]) == [
            "Completeness.Formula_Missing",
            "Effectiveness.Words_Stuck",
            "Security.Prohibition",
        ]
        assert list(result["type_ratio"]) == ["content", "response"]
        assert list(result["type_ratio"]["content"]) == [
            "Completeness.Formula_Missing",
            "Effectiveness.Words_Stuck",
            "Security.Prohibition",
        ]

    def test_add_token_usage_and_to_dict(self):
        """测试 LLM token 使用量统计输出"""
        summary = SummaryModel(task_name="test_task", task_id="test_token_001")

        summary.add_token_usage(
            "content",
            "LLMTextQualityV5",
            TokenUsage(
                prompt_tokens=10,
                completion_tokens=4,
                total_tokens=14,
                reasoning_tokens=1,
                cached_tokens=3,
                model="gpt-test",
                provider="openai",
            ),
        )
        summary.add_token_usage(
            "content",
            "LLMTextQualityV5",
            TokenUsage(
                prompt_tokens=8,
                completion_tokens=5,
                total_tokens=13,
                model="gpt-test",
                provider="openai",
            ),
        )

        result = summary.to_dict()

        stats = result["token_usage"]["content"]["LLMTextQualityV5"]
        assert stats["prompt_tokens"] == 18
        assert stats["completion_tokens"] == 9
        assert stats["total_tokens"] == 27
        assert stats["reasoning_tokens"] == 1
        assert stats["cached_tokens"] == 3
        assert stats["calls"] == 2
        assert stats["records"] == 2
        assert stats["models"] == {"gpt-test": 2}
        assert "providers" not in stats
        assert stats["sources"] == {"provider": 2}

    def test_add_statistics_and_to_dict(self):
        summary = SummaryModel(task_name="test_task")

        summary.add_statistics(
            "content",
            "ExampleMetric",
            {"formula_count": 2, "code_count": 1},
        )
        summary.add_statistics(
            "content",
            "ExampleMetric",
            {"formula_count": 3, "code_count": 4},
        )

        assert summary.to_dict()["statistics"] == {
            "content": {
                "ExampleMetric": {
                    "formula_count": 5,
                    "code_count": 5,
                }
            }
        }

    def test_multiple_metrics_different_score_counts(self):
        """测试不同指标有不同数量的分数"""
        summary = SummaryModel(
            task_name="test_task",
            task_id="test_010"
        )

        # Metric1 有 3 个分数
        summary.add_metric_score("field1", "Metric1", 8.0)
        summary.add_metric_score("field1", "Metric1", 9.0)
        summary.add_metric_score("field1", "Metric1", 7.0)

        # Metric2 有 5 个分数
        for score in [6.0, 7.0, 8.0, 9.0, 10.0]:
            summary.add_metric_score("field1", "Metric2", score)

        # 计算统计值
        summary.calculate_metrics_score_averages()

        # 验证统计结果
        assert summary.metrics_score_stats["field1"]["Metric1"]["score_count"] == 3
        assert summary.metrics_score_stats["field1"]["Metric2"]["score_count"] == 5
        assert summary.metrics_score_stats["field1"]["Metric1"]["score_average"] == 8.0
        assert summary.metrics_score_stats["field1"]["Metric2"]["score_average"] == 8.0

    def test_score_rounding(self):
        """测试分数的四舍五入"""
        summary = SummaryModel(
            task_name="test_task",
            task_id="test_011"
        )

        # 添加会产生小数的分数
        summary.add_metric_score("field1", "TestMetric", 8.333)
        summary.add_metric_score("field1", "TestMetric", 9.666)
        summary.add_metric_score("field1", "TestMetric", 7.111)

        # 计算统计值
        summary.calculate_metrics_score_averages()

        # 验证四舍五入
        stats = summary.metrics_score_stats["field1"]["TestMetric"]
        # (8.333 + 9.666 + 7.111) / 3 = 8.37
        assert stats["score_average"] == 8.37
        assert stats["score_min"] == 7.11
        assert stats["score_max"] == 9.67

    def test_rag_evaluation_scenario(self):
        """测试 RAG 评估场景：5个指标的完整评估"""
        summary = SummaryModel(
            task_name="rag_evaluation",
            task_id="rag_001"
        )

        # 模拟 5 个 RAG 指标，每个指标有 10 个样本
        rag_metrics = [
            "LLMRAGFaithfulness",
            "LLMRAGAnswerRelevancy",
            "LLMRAGContextRelevancy",
            "LLMRAGContextRecall",
            "LLMRAGContextPrecision"
        ]

        # 为每个指标添加 10 个分数
        for metric in rag_metrics:
            for i in range(10):
                # 模拟不同的分数
                score = 7.0 + (i % 3)  # 7.0, 8.0, 9.0 循环
                summary.add_metric_score("field1", metric, score)

        # 计算统计值
        summary.calculate_metrics_score_averages()

        # 验证所有指标都有统计
        assert "field1" in summary.metrics_score_stats
        assert len(summary.metrics_score_stats["field1"]) == 5
        for metric in rag_metrics:
            assert metric in summary.metrics_score_stats["field1"]
            assert summary.metrics_score_stats["field1"][metric]["score_count"] == 10

        # 验证总平均分
        overall_avg = summary.get_metrics_score_overall_average("field1")
        # 7.0, 8.0, 9.0 循环10次：(7+8+9)*3 + 7 = 79, 79/10 = 7.9
        assert overall_avg == 7.9
