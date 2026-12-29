"""
RAG 评估器共用：读取判官给出的 0/1 结论
"""

from typing import List

from dingo.utils.exception import ConvertJsonError

_TEXT_VERDICTS = {"0": 0, "1": 1, "false": 0, "true": 1}


def read_verdicts(metric: str, items, key: str, response: str) -> List[int]:
    """返回每一项的结论（0 或 1）；有任何一个读不出来就抛出 ConvertJsonError。

    把读不出来的结论当成 0 或 1，等于替判官下了它没有下过的结论。

    Args:
        metric: 评估器名称，用于错误信息
        items: 判官回复中的列表，每一项是一个对象
        key: 结论所在的字段名
        response: 判官的原始回复，用于错误信息
    """
    if not isinstance(items, list):
        raise ConvertJsonError(f"{metric} response has no list of '{key}' values: {response[:500]}")
    verdicts = []
    for i, item in enumerate(items, 1):
        verdict = item.get(key) if isinstance(item, dict) else None
        if isinstance(verdict, str):
            verdict = _TEXT_VERDICTS.get(verdict.lower())
        # true/false 与 1/0 相等，也会被接受
        if verdict not in (0, 1):
            raise ConvertJsonError(f"{metric} item {i} has no 0/1 '{key}': {response[:500]}")
        verdicts.append(int(verdict))
    return verdicts
