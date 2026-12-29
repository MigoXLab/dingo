from dingo.utils.exception import ConvertJsonError


def read_score(parsed: dict, field: str, highest: int = 10) -> float:
    """Return the score from 0 to highest that the prompt asks for, or raise ConvertJsonError.

    Without it there is no judgement, so it must not fall back to 0.
    """
    raw = parsed.get(field)
    if raw is None or isinstance(raw, bool):
        raise ConvertJsonError(f"no usable {field}: {raw!r}")
    try:
        score = float(raw)
    except (TypeError, ValueError, OverflowError) as e:
        raise ConvertJsonError(f"{field} is not a number: {raw!r}") from e
    # Written so NaN fails too: every comparison with NaN is False.
    if not 0.0 <= score <= highest:
        raise ConvertJsonError(f"{field} is outside 0-{highest}: {raw!r}")
    return score
