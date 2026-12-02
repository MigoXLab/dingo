"""Repository-code quality V3: the code_validator main-QC decision policy."""

from __future__ import annotations
import random

from dingo.io.input import Data, RequiredField
from dingo.io.output.eval_detail import EvalDetail
from dingo.model import Model
from dingo.model.llm.code_quality.base_code_quality import BaseCodeEvaluation, configured_evaluator
from dingo.model.llm.repository_code_quality.common.llm_repository_candidate_review import LLMRepositoryCandidateReview
from dingo.model.rule.repository_code_quality.rule_code_validator import RuleRepositoryCodeValidator

EXCLUDED_CODES = {
    "syntax_error", "truncated_code", "syntax_parser_unavailable",
    "syntax_grammar_untrusted", "syntax_dialect_ambiguous", "syntax_cross_version_review",
    "duplicate_sha256", "normalized_duplicate", "near_duplicate",
    "structured_content_duplicate", "structured_content_near_duplicate",
    "extreme_length", "invalid_unicode", "illegal_control_chars",
    "line_duplication", "char_composition", "binary_signature",
    "byte_length_mismatch", "pii_masking_audit",
}
HEADER_SAMPLE_CODES = {
    "copyright_notice", "license_present", "generated_banner",
    "other_boilerplate", "confidentiality_notice",
}
ESCALATION_CODES = {
    "gitleaks_secret_candidate", "hardcoded_secret", "credential_assignment_secret",
    "personal_identifier_pii", "contact_pii", "reportable_ip_pii",
    "pii_step1_review", "malware_candidate", "malware_signature_hit",
    "illegal_content_candidate", "political_content_candidate",
}
REVIEWABLE_CODES = {
    "malware_candidate", "illegal_content_candidate", "political_content_candidate",
    "secret_leak", "language_label_mismatch", "contextual_character_anomaly",
    "template_code", "confidentiality_notice", "generated_artifact",
    "pii_step1_fail", "pii_leak", "pii_step1_review", "pii_step2_fail",
    "pii_step3_fail", "hardcoded_secret", "gitleaks_secret_candidate",
    "credential_assignment_secret", "personal_identifier_pii", "contact_pii",
    "reportable_ip_pii", "malware_signature_hit", "encoded_blob",
    "language_label_review", "language_postfix_mismatch_review",
    "contextual_format_character_review", "control_character_literal_review",
    "terminal_nul_review", "terminal_dos_eof_review", "template_code_review",
    "generated_artifact_review", "dependency_build_cache_path_review",
    "stub_document_review", "link_farm_review", "fence_duplicate_label_review",
    "decode_warning_review", "text_encoding_review", "crawl_date_review",
    "synthetic_mark_review", "dependency_build_cache_path", "copyright_notice",
    "license_present", "generated_banner", "other_boilerplate",
}


def _review_selected(track_id: str, code: str, rate: float) -> bool:
    if code in EXCLUDED_CODES or code not in REVIEWABLE_CODES:
        return False
    if code not in HEADER_SAMPLE_CODES:
        return True
    # Stable per-record sampling so LocalExecutor batch size and worker count
    # cannot change which header candidates are reviewed.
    return random.Random(f"20261119:{track_id}:{code}").random() < rate


def _extract_disposition(reason: str) -> str:
    for disposition in ("fail", "review", "not_evaluated", "pass"):
        if reason.startswith(f"[{disposition}]"):
            return disposition
    return "review"


def _replay_findings(labels: list[str], reasons: list[str], verdicts: dict[str, str]) -> tuple[bool, bool, bool]:
    hard = []
    review = []
    coverage = False
    for label, reason in zip(labels, reasons):
        if label == "QUALITY_GOOD":
            continue
        code = label.removeprefix("CodeValidator.") if label.startswith("CodeValidator.") else label
        disposition = _extract_disposition(reason)
        verdict = verdicts.get(code)
        if disposition == "not_evaluated":
            coverage = True
        elif disposition == "fail":
            if verdict != "overturned":
                hard.append(code)
        elif disposition == "review":
            if code in ESCALATION_CODES and verdict == "confirmed":
                hard.append(code)
            elif verdict != "overturned":
                review.append(code)
    failed = bool(hard)
    return failed, bool(review) and not failed, coverage


@Model.llm_register("LLMRepositoryCodeQualityPipelineV3")
class LLMRepositoryCodeQualityPipelineV3(BaseCodeEvaluation):
    """code_validator main-QC policy as repository pipeline version 3.

    Following the repository's frozen-snapshot versioning (V1 initial entry,
    V2 handover-line extension), V3 carries the code_validator main-QC decision
    policy: rule-battery findings are the only candidate source, selected
    review candidates go to the model, and fail/review/coverage dispositions
    are replayed through three pools. It adds no Dingo-only advertisement,
    security, or repetition rules, so verdicts stay aligned with the reference
    implementation.
    """

    prompt = LLMRepositoryCandidateReview.prompt
    _required_fields = [RequiredField.TRACK_ID, RequiredField.SOURCE,
                        RequiredField.CONTENT, RequiredField.LANGUAGE]

    @classmethod
    def eval(cls, input_data: Data) -> EvalDetail:
        config = cls.dynamic_config.model_copy(deep=True)
        for scanner in ("clamav", "gitleaks"):
            if f"{scanner}_enabled" not in (config.model_extra or {}):
                setattr(config, f"{scanner}_enabled", True)
        setattr(config, "repository_scan_metric", cls.__name__)
        rule_runtime = type("RepositoryCodeValidatorRuleRuntime", (RuleRepositoryCodeValidator,), {
            "dynamic_config": config,
        })
        rule_result = rule_runtime.eval(input_data)
        if not config.key or not config.api_url or not config.model:
            raise ValueError("LLMRepositoryCodeQualityPipelineV3 requires key, api_url, and model")
        labels = list(rule_result.label or [])
        reasons = list(rule_result.reason or [])
        reviewed = 0
        confirmed = 0
        overturned = 0
        errors = 0
        verdicts = {}
        usage = None
        rate = float(getattr(config, "header_sample_rate", 0.01))
        if not 0 <= rate <= 1:
            raise ValueError("header_sample_rate must be between 0 and 1")
        for index, (label, reason) in enumerate(zip(labels, reasons)):
            if not label.startswith("CodeValidator."):
                continue
            code = label.removeprefix("CodeValidator.")
            if not isinstance(getattr(input_data, "content", None), str):
                continue
            if not _review_selected(str(getattr(input_data, "track_id", "")), code, rate):
                continue
            # The rule battery is the only source of candidates. Additional
            # Dingo security, advertisement and repetition checks are omitted.
            candidate = input_data.model_copy(update={
                "repository_review_code": code,
                "repository_review_evidence": reason,
            })
            stage_config = config.model_copy(deep=True)
            for key in tuple(stage_config.model_extra or {}):
                if key.startswith(("clamav_", "gitleaks_", "repository_scan_")) or key == "header_sample_rate":
                    stage_config.model_extra.pop(key)
            runtime = configured_evaluator(LLMRepositoryCandidateReview, stage_config)
            try:
                result = runtime.eval(candidate)
            except Exception:
                errors += 1
                continue
            finally:
                client = getattr(runtime, "client", None)
                if callable(getattr(client, "close", None)):
                    client.close()
            if result.usage is not None:
                usage = cls._merge_token_usage(usage, result.usage)
            if not result.applicable:
                errors += 1
                continue
            reviewed += 1
            if result.status:
                confirmed += 1
                verdicts[code] = "confirmed"
            elif result.verdict == "pass":
                overturned += 1
                verdicts[code] = "overturned"
            else:
                verdicts[code] = "uncertain"
            reasons[index] = f"{reason}; model_verdict={verdicts[code]}"
        failed, has_review, coverage = _replay_findings(labels, reasons, verdicts)
        coverage = coverage or errors > 0
        if errors:
            labels.append("REVIEW_EXECUTION_ERROR.CandidateReview")
            reasons.append(f"{errors} model candidate review(s) failed; original rule dispositions retained.")
        return EvalDetail(
            metric=cls.__name__,
            status=failed,
            verdict="issue" if failed else "warning" if has_review else "pass",
            score=None if errors else (0 if failed else 1),
            label=labels,
            reason=reasons,
            usage=usage,
            statistics={
                "failed_records": int(failed),
                "review_records": int(has_review and not failed),
                "coverage_gap_records": int(coverage),
                "model_reviewed": reviewed,
                "model_confirmed": confirmed,
                "model_overturned": overturned,
                "model_errors": errors,
            },
        )
