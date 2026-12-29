"""Model adjudication of placeholder bodies that look like an intentional contract.

Stage two for the TODO / NotImplemented scan. Bodies with no surrounding contract are hard
findings from ``placeholder_implementation_findings``. What arrives here is a stub whose
file declares an abstract class, interface, extension point, one-way converter, or
optional callback, so the stub may be exactly what the contract asks for. The reviewer
decides; the specific public label is then derived from the rule's ``reason_code`` by
``placeholder_confirmed_finding``, which keeps the taxonomy deterministic.
"""

import json

from pydantic import BaseModel, ConfigDict, Field

from dingo.io.output.eval_detail import EvalDetail
from dingo.model.llm.code_quality.base_code_quality import BaseCodeEvaluation, parse_response


class PlaceholderDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    placeholder_implementation: bool
    reason: str = Field(min_length=1)


class LLMRepositoryPlaceholderReview(BaseCodeEvaluation):
    """Internal stage; the public entry point is the repository pipeline.

    Emits an interim ``Effectiveness.Placeholder_Implementation`` label. The pipeline
    rewrites it to ``Effectiveness.NotImplemented_Placeholder`` or
    ``Effectiveness.Todo_Empty_Implementation`` from the candidate's ``reason_code``, so
    the model never has to echo taxonomy names.
    """

    prompt = """
You are a precision-first code reviewer for repository source-code training data.
A deterministic scan found a method or function body with no real logic, and the file
declares a contract that might legitimately explain it. You receive the stub with its
surrounding declaration, the contract context the rule detected, and the head of the file.
Decide whether the stub is a defect in this training record.

Confirm placeholder_implementation=true when the body is unfinished work rather than a
contract: a concrete class or module that is expected to run, an override of a real
superclass method, a public API or handler whose body is only `pass`, `return null`,
`return 0`, or an unconditional `raise NotImplementedError`, a TODO that was never
resolved, or IDE template residue such as "TODO Auto-generated method stub" left in
shipped code.

Return false when the stub is the intended implementation:
- an abstract method, interface method, protocol method, or virtual/overridable hook whose
  subclasses supply the body, especially when the same file or class declares it abstract;
- a template-method or extension-point base class (Base*, Abstract*, *Provider, *Adapter,
  *Backend, *Plugin, *Step) documenting that subclasses must override;
- an optional callback or no-op listener that is meant to be empty, such as windowOpened,
  onProgressChanged, onCancel, before, or after;
- a deliberately one-way converter or serializer, for example ConvertBack on an
  IValueConverter or WriteJson on a JsonConverter whose CanWrite is false;
- a documented not-supported operation that intentionally raises NotImplementedError with
  an explanatory message, and stubs in scaffolding, examples, or tutorials whose purpose
  is to show the shape of an override.

Judge only what is shown. Return only JSON:
{"placeholder_implementation":true|false,"reason":"brief explanation naming the deciding evidence"}
"""

    _MAX_CANDIDATES = 3

    @classmethod
    def build_messages(cls, input_data):
        candidates = getattr(input_data, "repository_placeholder_candidates", []) or []
        meta = getattr(input_data, "file_meta", None)
        payload = {
            "file_path": meta.get("file_path") if isinstance(meta, dict) else None,
            "file_name": meta.get("file_name") if isinstance(meta, dict) else None,
            "language": getattr(input_data, "language", None),
            "candidates": [
                {
                    "symbol": candidate.get("symbol"),
                    "contract_context": candidate.get("review_context"),
                    "audit_reason": candidate.get("audit_reason"),
                    "declaration": candidate.get("declaration"),
                    "file_head": candidate.get("file_head"),
                }
                for candidate in candidates[: cls._MAX_CANDIDATES]
            ],
            "total_candidates": len(candidates),
        }
        return [
            {"role": "system", "content": cls.prompt},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ]

    @classmethod
    def process_response(cls, response):
        parsed = parse_response(response, PlaceholderDecision)
        confirmed = parsed.placeholder_implementation
        return EvalDetail(
            metric=cls.__name__,
            status=confirmed,
            score=0 if confirmed else 1,
            label=["Effectiveness.Placeholder_Implementation"] if confirmed else ["QUALITY_GOOD"],
            reason=[parsed.reason],
        )
