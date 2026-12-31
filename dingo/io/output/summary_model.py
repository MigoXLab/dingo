import math
from typing import Any, Dict, Iterable, List

from pydantic import BaseModel, Field

from dingo.io.output.eval_detail import TokenUsage


class LabelStat(BaseModel):
    label: str
    sample_count: int
    sample_ratio: float


class SummaryModel(BaseModel):
    task_id: str = ''
    task_name: str = ''
    # eval_group: str = ''
    input_path: str = ''
    output_path: str = ''
    create_time: str = ''
    finish_time: str = ''
    score: float = 0.0
    num_good: int = 0
    num_bad: int = 0
    total: int = 0
    # Records where every evaluation came back not applicable (applicable=False)
    # and none found an issue, e.g. a judge call that failed or a rule that does
    # not apply to the record. They stay in num_good and total, but not in score.
    num_not_applicable: int = 0
    # Failed evaluations as {field_key: {metric: count}}, whatever result_save keeps.
    # A record that another evaluator judged is counted here but not in num_not_applicable.
    execution_errors: Dict[str, Dict[str, int]] = Field(default_factory=dict)
    type_count: Dict[str, Dict[str, int]] = Field(default_factory=dict)
    type_ratio: Dict[str, Dict[str, float]] = Field(default_factory=dict)
    label_stats: Dict[str, List[LabelStat]] = Field(default_factory=dict)

    # 新增：指标分数统计（用于RAG等评估场景）
    # 结构：{field_key: {metric_name: {score_average, score_count, ...}}}
    metrics_score_stats: Dict[str, Dict[str, Dict[str, Any]]] = Field(default_factory=dict)
    token_usage_stats: Dict[str, Dict[str, Dict[str, Any]]] = Field(default_factory=dict)
    statistics: Dict[str, Dict[str, Dict[str, int]]] = Field(default_factory=dict)
    input_args: Dict[str, Any] = Field(default_factory=dict)

    def calculate_score(self) -> float:
        """Share of applicable records with no issue, as a percentage.

        Not-applicable records are counted in num_good but carry no verdict, so
        they are left out of both sides of the ratio. With no applicable record
        the score is 0.0, the same value an empty run reports.
        """
        applicable_total = self.total - self.num_not_applicable
        if applicable_total <= 0:
            return 0.0
        applicable_good = self.num_good - self.num_not_applicable
        return round(applicable_good / applicable_total * 100, 2)

    @staticmethod
    def expand_label_paths(label: str) -> List[str]:
        """Expand one label into its dot-delimited parent paths."""
        parts = label.split('.')
        return ['.'.join(parts[:index]) for index in range(1, len(parts) + 1)]

    def add_label_sample(self, field_key: str, labels: Iterable[str]):
        """Count each label path once for one sample and field."""
        label_paths = {
            path
            for label in labels
            for path in self.expand_label_paths(label)
        }
        if not label_paths:
            return
        stats_by_label = {
            stat.label: stat
            for stat in self.label_stats.setdefault(field_key, [])
        }
        for label_path in label_paths:
            stat = stats_by_label.get(label_path)
            if stat is None:
                stat = LabelStat(
                    label=label_path,
                    sample_count=0,
                    sample_ratio=0.0,
                )
                self.label_stats[field_key].append(stat)
                stats_by_label[label_path] = stat
            stat.sample_count += 1

    def calculate_label_stats_ratios(self):
        """Refresh label ratios after the summary total is known."""
        for field_key, stats in self.label_stats.items():
            for stat in stats:
                stat.sample_ratio = (
                    round(stat.sample_count / self.total, 6)
                    if self.total > 0
                    else 0.0
                )
            self.label_stats[field_key] = sorted(
                stats,
                key=lambda stat: stat.label,
            )

    def add_metric_score(self, field_key: str, metric_name: str, score: float):
        """
        添加指标分数到统计中

        Args:
            field_key: 字段名（如 'user_input,response'）
            metric_name: 指标名称（如 LLMRAGFaithfulness）
            score: 分数值
        """
        metric_stats = self.metrics_score_stats.setdefault(field_key, {}).setdefault(
            metric_name,
            {
                'score_average': 0.0,
                'score_count': 0,
                'score_min': None,
                'score_max': None,
                # Running values, dropped by calculate_metrics_score_averages. The summary
                # is copied after every batch, so it must not hold every single score.
                'score_sum': 0.0,
                'squared_deviations': 0.0,
            }
        )

        count = metric_stats['score_count']
        if count == 0:
            metric_stats['score_min'] = metric_stats['score_max'] = score
        else:
            metric_stats['score_min'] = min(metric_stats['score_min'], score)
            metric_stats['score_max'] = max(metric_stats['score_max'], score)
            # Welford's update of the sum of squared deviations from the mean
            deviation = score - metric_stats['score_sum'] / count
            metric_stats['squared_deviations'] += deviation * deviation * count / (count + 1)
        metric_stats['score_sum'] += score
        metric_stats['score_count'] = count + 1

    def add_token_usage(self, field_key: str, metric_name: str, usage: TokenUsage):
        """
        添加 LLM token 使用量到统计中

        Args:
            field_key: 字段名（如 'user_input,response'）
            metric_name: 指标名称（如 LLMTextQualityV5）
            usage: 单次 LLM 调用的 token 使用量
        """
        usage_stats = self.token_usage_stats.setdefault(field_key, {}).setdefault(
            metric_name,
            {
                'prompt_tokens': 0,
                'completion_tokens': 0,
                'total_tokens': 0,
                'reasoning_tokens': 0,
                'cached_tokens': 0,
                'calls': 0,
                'records': 0,
                'models': {},
                'sources': {},
            },
        )

        for token_field in [
            'prompt_tokens',
            'completion_tokens',
            'total_tokens',
            'reasoning_tokens',
            'cached_tokens',
        ]:
            value = getattr(usage, token_field, None)
            if value is not None:
                usage_stats[token_field] += int(value)

        calls = int(usage.calls or 1)
        usage_stats['calls'] += calls
        usage_stats['records'] += 1

        if usage.model:
            usage_stats['models'][usage.model] = (
                usage_stats['models'].get(usage.model, 0) + calls
            )
        if usage.source:
            usage_stats['sources'][usage.source] = (
                usage_stats['sources'].get(usage.source, 0) + calls
            )

    def add_statistics(
        self,
        field_key: str,
        metric_name: str,
        statistics: Dict[str, int],
    ):
        """Add one evaluator's per-sample statistics to the summary."""
        metric_counts = self.statistics.setdefault(field_key, {}).setdefault(
            metric_name,
            {},
        )
        for name, count in statistics.items():
            metric_counts[name] = metric_counts.get(name, 0) + count

    def add_execution_error(self, field_key: str, metric_name: str, count: int = 1):
        """Count evaluations of one evaluator that failed to run."""
        metric_counts = self.execution_errors.setdefault(field_key, {})
        metric_counts[metric_name] = metric_counts.get(metric_name, 0) + count

    def calculate_metrics_score_averages(self):
        """
        计算所有字段和指标分数的平均值、最小值、最大值、标准差
        """
        for metrics in self.metrics_score_stats.values():
            for stats in metrics.values():
                count = stats['score_count']
                score_sum = stats.pop('score_sum')
                squared_deviations = stats.pop('squared_deviations')
                stats['score_average'] = round(score_sum / count, 2)
                stats['score_min'] = round(stats['score_min'], 2)
                stats['score_max'] = round(stats['score_max'], 2)
                if count > 1:
                    stats['score_std_dev'] = round(math.sqrt(squared_deviations / count), 2)

    def get_metrics_score_summary(self, field_key: str) -> Dict[str, float]:
        """
        获取指定字段的指标分数汇总（只包含平均值）

        Args:
            field_key: 字段名

        Returns:
            指标名称到平均分数的映射
        """
        if field_key not in self.metrics_score_stats:
            return {}
        summary = {}
        for metric_name, stats in self.metrics_score_stats[field_key].items():
            if not isinstance(stats, dict):
                # Retrieval evaluations store the final value itself.
                summary[metric_name] = stats
            elif 'score_average' in stats:
                summary[metric_name] = stats['score_average']
        return summary

    def get_metrics_score_overall_average(self, field_key: str) -> float:
        """
        计算指定字段所有指标分数的总平均分

        Args:
            field_key: 字段名

        注意：包含所有指标（即使平均分为 0），因为 0 分也是一个重要的评估信号

        Returns:
            总平均分
        """
        if field_key not in self.metrics_score_stats:
            return 0.0

        averages = [
            stats['score_average']
            for stats in self.metrics_score_stats[field_key].values()
            if isinstance(stats, dict) and 'score_average' in stats
        ]
        return round(sum(averages) / len(averages), 2) if averages else 0.0

    def to_dict(self):
        sorted_type_count = {
            field_key: dict(sorted(type_counts.items()))
            for field_key, type_counts in sorted(self.type_count.items())
        }
        sorted_type_ratio = {
            field_key: dict(sorted(type_ratios.items()))
            for field_key, type_ratios in sorted(self.type_ratio.items())
        }
        sorted_label_stats = {
            field_key: [
                stat.model_dump()
                for stat in sorted(stats, key=lambda item: item.label)
            ]
            for field_key, stats in sorted(self.label_stats.items())
        }
        result = {
            'task_id': self.task_id,
            'task_name': self.task_name,
            # 'eval_group': self.eval_group,
            'input_path': self.input_path,
            'output_path': self.output_path,
            'create_time': self.create_time,
            'finish_time': self.finish_time,
            'score': self.score,
            'num_good': self.num_good,
            'num_bad': self.num_bad,
            'total': self.total,
            'num_not_applicable': self.num_not_applicable,
            'type_count': sorted_type_count,
            'type_ratio': sorted_type_ratio,
            'label_stats': sorted_label_stats,
        }

        # 如果有指标分数统计，以层级结构添加到输出中（与 type_ratio 结构一致）
        if self.metrics_score_stats:
            result['metrics_score'] = {}
            for field_key, metrics in self.metrics_score_stats.items():
                entry = {
                    'stats': metrics,
                    'summary': self.get_metrics_score_summary(field_key),
                }
                # Plain values can be rates and counts, which have no common average.
                if all(isinstance(stats, dict) for stats in metrics.values()):
                    entry['overall_average'] = self.get_metrics_score_overall_average(field_key)
                result['metrics_score'][field_key] = entry

        if self.token_usage_stats:
            result['token_usage'] = self.token_usage_stats

        if self.statistics:
            result['statistics'] = self.statistics

        if self.execution_errors:
            result['execution_errors'] = {
                field_key: dict(sorted(metric_counts.items()))
                for field_key, metric_counts in sorted(self.execution_errors.items())
            }

        result['input_args'] = self.input_args

        return result
