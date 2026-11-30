"""Adjudicate repository-code issue candidates with Dingo's LLM client."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from dingo.io.output.eval_detail import EvalDetail
from dingo.model.llm.code_quality.base_code_quality import BaseCodeEvaluation, parse_response
from .main_qc_model_policy import DIMENSION_CRITERIA, DIMENSIONS, PROMPT_TEMPLATE, select_content


class CandidateDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    verdict: Literal["confirmed", "overturned", "uncertain"]
    rationale: str = Field(min_length=1)


class LLMRepositoryCandidateReview(BaseCodeEvaluation):
    """Internal stage; one review per issue code and record."""

    prompt = PROMPT_TEMPLATE

    @classmethod
    def build_messages(cls, input_data):
        content = input_data.content
        if not isinstance(content, str):
            raise ValueError("Repository candidate review requires string content")
        code = input_data.repository_review_code
        evidence = input_data.repository_review_evidence
        if evidence.startswith("[") and "] " in evidence:
            evidence = evidence.split("] ", 1)[1]
        if ": " in evidence:
            evidence = evidence.split(": ", 1)[1]
        file_meta = getattr(input_data, "file_meta", None)
        file_name = file_meta.get("file_name", "") if isinstance(file_meta, dict) else ""
        max_chars = int(getattr(cls.dynamic_config, "max_chars", 6000))
        prompt = PROMPT_TEMPLATE.format(
            dimension=DIMENSIONS.get(code, code),
            criteria=DIMENSION_CRITERIA.get(code, DIMENSION_CRITERIA["_default"]),
            signals=evidence[:500],
            file_name=file_name,
            language=getattr(input_data, "language", "?"),
            content=select_content(content, code, evidence, max_chars),
        )
        return [{"role": "user", "content": prompt}]

    @classmethod
    def process_response(cls, response):
        decision = parse_response(response, CandidateDecision)
        return EvalDetail(
            metric=cls.__name__, status=decision.verdict == "confirmed",
            verdict={"confirmed": "issue", "overturned": "pass", "uncertain": "warning"}[decision.verdict],
            score=None if decision.verdict == "uncertain" else (0 if decision.verdict == "confirmed" else 1),
            label=["QUALITY_GOOD"], reason=[decision.rationale],
        )
