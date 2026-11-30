"""Rule-first and LLM-assisted repository code quality pipeline."""

from __future__ import annotations

from dingo.io.input import Data
from dingo.io.input.required_field import RequiredField
from dingo.io.output.eval_detail import EvalDetail
from dingo.model import Model
from dingo.model.llm.code_quality.base_code_quality import BaseCodeEvaluation, configured_evaluator, execution_error
from dingo.model.llm.llm_text_advertisement import LLMTextAdvertisement
from dingo.model.llm.repository_code_quality.common.llm_repository_candidate_review import LLMRepositoryCandidateReview
from dingo.model.llm.repository_code_quality.common.llm_repository_security_review import LLMRepositorySecurityPolitics, LLMRepositorySecurityProhibition
from dingo.model.llm.repository_code_quality.common.llm_repository_sensitive_review import LLMRepositorySensitiveReview
from dingo.model.llm.repository_code_quality.common.rules_schema import REQUIRED_FIELDS
from dingo.model.llm.repository_code_quality.common.rules_sensitive import confirmed_security_findings, contextual_security_candidates, security_candidates, security_evidence
from dingo.model.llm.repository_code_quality.common.rules_similarity import intra_document_repetition
from dingo.model.rule.repository_code_quality.rule_code_validator import RuleRepositoryCodeValidator


@Model.llm_register("LLMRepositoryCodeQualityPipeline")
class LLMRepositoryCodeQualityPipeline(BaseCodeEvaluation):
    """Imported repository rules followed by Dingo security and model review."""

    # The schema hard gate in eval() validates exactly these fields, so they are
    # the metric contract. Field-mapping consumers (e.g. Dingo SaaS) project each
    # record down to the required fields; advertising only `content` made every
    # record fail Effectiveness.Missing_Required before any LLM stage ran.
    _required_fields = [RequiredField(name) for name in REQUIRED_FIELDS]
    prompt = "\n".join((
        "Repository code quality pipeline with deterministic validation and contextual review.",
        LLMTextAdvertisement.prompt,
        LLMRepositorySensitiveReview.prompt,
        LLMRepositorySecurityProhibition.prompt,
        LLMRepositorySecurityPolitics.prompt,
        LLMRepositoryCandidateReview.prompt,
    ))
    _metric_info = {
        "category": "Pretrain Text Quality Assessment Metrics",
        "metric_name": "LLMRepositoryCodeQualityPipeline",
        "description": (
            "Imported code_validator record and duplicate checks, plus Dingo security, "
            "advertisement, prohibited/political content, and repetition review."
        ),
        "examples": "docs/repository_code_quality.md",
    }

    @classmethod
    def _run_stage(cls, evaluator, input_data, config):
        stage_config = config.model_copy(deep=True)
        # Scanner options belong to the repository adapter, not the provider
        # request. Consume them here without extending shared client methods.
        for key in tuple(stage_config.model_extra or {}):
            if key.startswith(("clamav_", "gitleaks_", "repository_scan_")):
                stage_config.model_extra.pop(key)
        runtime = configured_evaluator(evaluator, stage_config)
        try:
            return runtime.eval(input_data.model_copy(deep=True))
        finally:
            client = getattr(runtime, "client", None)
            if callable(getattr(client, "close", None)):
                client.close()

    @classmethod
    def eval(cls, input_data: Data):
        config = cls.dynamic_config.model_copy(deep=True)
        for scanner in ("clamav", "gitleaks"):
            if f"{scanner}_enabled" not in (config.model_extra or {}):
                setattr(config, f"{scanner}_enabled", True)
        setattr(config, "repository_scan_metric", cls.__name__)
        # Keep scanner settings scoped to this evaluator invocation; the
        # framework's shared rule class must not inherit another task's config.
        rule_runtime = type(RuleRepositoryCodeValidator.__name__, (RuleRepositoryCodeValidator,), {
            "dynamic_config": config,
        })
        rule_result = rule_runtime.eval(input_data)
        # Always collect deterministic findings before model review. A rule
        # failure does not prevent the remaining quality dimensions from running.
        if not isinstance(getattr(input_data, "content", None), str):
            return EvalDetail(
                metric=cls.__name__,
                status=rule_result.status,
                verdict=rule_result.verdict,
                score=rule_result.score,
                label=rule_result.label,
                reason=rule_result.reason,
                statistics=rule_result.statistics,
                rubric_version=cls.rubric_version(),
            )
        candidates = security_candidates(input_data.content)
        confirmed_security = confirmed_security_findings(candidates)
        contextual_candidates = contextual_security_candidates(candidates)
        review_input = input_data.model_copy(update={"repository_security_candidates": contextual_candidates})
        stages = [
            ("advertisement", LLMTextAdvertisement, input_data),
            ("prohibition", LLMRepositorySecurityProhibition, input_data),
            ("politics", LLMRepositorySecurityPolitics, input_data),
        ]
        # Whole-record placeholders and empty payloads contain no useful
        # material for contextual review. Deterministic checks have already run.
        if not input_data.content.strip() or any(
            label in {"CodeValidator.placeholder_content", "CodeValidator.error_placeholder_content"}
            for label in rule_result.label or []
        ):
            stages = []
        if contextual_candidates and stages:
            stages.insert(1, ("sensitive", LLMRepositorySensitiveReview, review_input))
        if stages:
            for label, reason in zip(rule_result.label or [], rule_result.reason or []):
                code = label.removeprefix("CodeValidator.")
                if code in {"malware_candidate", "gitleaks_secret_candidate"}:
                    candidate_input = input_data.model_copy(update={
                        "repository_review_code": code, "repository_review_evidence": reason,
                    })
                    stages.append((code, LLMRepositoryCandidateReview, candidate_input))

        stage_results = []
        for name, evaluator, data in stages:
            try:
                stage_results.append((name, cls._run_stage(evaluator, data, config)))
            except Exception as exc:
                stage_results.append((name, execution_error(evaluator.__name__, type(exc).__name__)))

        findings = [
            {"label": label, "reason": reason}
            for label, reason in zip(rule_result.label or [], rule_result.reason or [])
            if label != "QUALITY_GOOD"
        ]
        findings.extend(confirmed_security)
        repeated = intra_document_repetition(input_data.content)
        if repeated:
            findings.append(repeated)
        errors = []
        for name, result in stage_results:
            if not result.applicable:
                error_type = next(
                    (
                        label.removeprefix("REVIEW_EXECUTION_ERROR.")
                        for label in (result.label or [])
                        if label.startswith("REVIEW_EXECUTION_ERROR.")
                    ),
                    "UnknownError",
                )
                # Provider errors may contain the full model response, including
                # source fragments. Keep only the stage and error class in output.
                errors.append((name, error_type))
                continue
            if name in {"malware_candidate", "gitleaks_secret_candidate"}:
                disposition = "fail" if result.status else "review" if result.verdict == "warning" else "pass"
                for finding in findings:
                    if finding["label"] == f"CodeValidator.{name}":
                        finding["reason"] = f"[{disposition}] Model review: {(result.reason or [''])[0]}; rule evidence: {finding['reason']}"
                continue
            for index, label in enumerate(result.label or []):
                if label == "QUALITY_GOOD":
                    continue
                reason = (result.reason or [label])[min(index, len(result.reason or [label]) - 1)]
                if name == "sensitive":
                    category = {
                        "Security.PII_Exposure": "pii",
                        "Security.Internal_Endpoint_Exposure": "internal_endpoint",
                        "Security.Secret_Credentials": "secret",
                    }.get(label)
                    evidence = security_evidence(candidates, category) if category else ""
                    if evidence:
                        reason = f"{reason} Matched evidence: {evidence}."
                findings.append({"label": label, "reason": str(reason)})

        deduplicated = []
        labels_seen = set()
        for finding in findings:
            if finding["label"] not in labels_seen:
                labels_seen.add(finding["label"])
                deduplicated.append(finding)
        labels = [item["label"] for item in deduplicated]
        reasons = [item["reason"] for item in deduplicated]
        for stage, error_type in errors:
            labels.append(f"REVIEW_EXECUTION_ERROR.{stage}")
            reasons.append(f"{stage} stage failed with {error_type}.")

        has_hard_finding = rule_result.status or bool(confirmed_security) or repeated is not None or any(
            result.applicable and result.status for _, result in stage_results
        )
        has_review_finding = any(finding["reason"].startswith("[review]") for finding in findings)
        # A failed model stage is a coverage gap. Confirmed rule or model
        # findings remain applicable so LocalExecutor still counts bad records.
        applicable = not errors or has_hard_finding or has_review_finding
        result = EvalDetail(
            metric=cls.__name__,
            status=has_hard_finding,
            verdict="issue" if has_hard_finding else "warning" if has_review_finding else "pass",
            applicable=applicable,
            not_applicable_kind="execution_error" if errors and not applicable else None,
            score=None if errors else (0 if has_hard_finding else 1),
            label=labels or ["QUALITY_GOOD"],
            reason=reasons or ["All repository code checks passed."],
            rubric_version=cls.rubric_version(),
            statistics={
                "failed_records": int(has_hard_finding),
                "review_records": int(has_review_finding),
                "coverage_gap_records": int(bool(errors) or any(
                    str(reason).startswith("[not_evaluated]") for reason in reasons
                )),
            },
        )
        for _, stage_result in stage_results:
            result.usage = BaseCodeEvaluation._merge_token_usage(result.usage, stage_result.usage)
        return result
