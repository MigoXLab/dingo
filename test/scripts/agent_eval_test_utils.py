"""Builders for agent-evaluator test inputs shared by more than one test module."""

import copy


def labeling_output(label, **annotation_overrides):
    """Build one judge output shaped exactly as LLMAgentQueryDifficulty's prompt asks.

    ``label`` and ``annotation_overrides`` only change ``annotation``; a caller
    testing another section (null scoring items for an undeterminable label, a
    second demand) replaces it on the returned dict.
    """
    annotation = {
        "label": label,
        "undeterminable_reason": None,
        "expert_time": "T2",
        "expertise": 2,
        "reasoning": 2,
        "env_heavy": False,
        "verify_hard": False,
        "friction_task_inherent": False,
        "demand_abandoned": False,
        "difficulty_sources": ["expertise", "volume"],
        "reason": "核心 query 是按给定参数复现单一模型，有效攻关约 2 小时，专业深度与耗时加权后未达 hard 门槛。",
        "confidence": "high",
        "familiarity": "familiar",
        "data_issues": [],
        "notes": "",
    }
    annotation.update(copy.deepcopy(annotation_overrides))
    return {
        "time_audit": {
            "is_pure_callback": False,
            "is_continuation_session": False,
            "continuation_original_goal": None,
            "has_initial_answer_blueprint": False,
            "excluded_non_core_work": "阅读 6 份工作区文档、整理实验记录",
            "counted_core_cognitive_work": "按给定参数复现单一模型并核对指标",
            "core_hours_estimate": "2-3h",
        },
        "scoring_matrix": {
            "E": 2,
            "T_num": 2,
            "R": 2,
            "weighted_score": 13.0,
            "anti_fp_check": "N/A",
        },
        "demands": [{
            "id": "D1",
            "summary": "复现给定模型并报告指标",
            "turns": ["U1"],
            "outcome": "accepted",
            "verdict": "T2 / e2 / r2 (score=13.0) -> not_hard",
        }],
        "annotation": annotation,
        "trajectory": {
            "n_demands": 1,
            "hardest_demand": "D1",
            "friction_level": "F0",
            "origin": "real_user",
            "demand_visible": "full",
        },
    }
