"""
对比评估器共用：读取判官给出的 0/1/2 分数
"""

from dingo.utils.exception import ConvertJsonError


def read_score(metric: str, response_json: dict) -> int:
    """返回 score（0、1 或 2）；读不出来就抛出 ConvertJsonError。

    数字和写成文本的数字（如 "1"）都接受。缺失或超出范围的分数不能当成 0：
    0 的意思是判官认为"两者相当"，而判官并没有这样说。

    Args:
        metric: 评估器名称，用于错误信息
        response_json: 判官回复解析后的 JSON 对象
    """
    raw = score = response_json.get("score")
    if isinstance(score, str):
        try:
            score = float(score)
        except ValueError:
            score = None
    # True == 1，但 true 没有说明哪个工具更好
    if isinstance(score, bool) or score not in (0, 1, 2):
        raise ConvertJsonError(f"{metric} response has no 0/1/2 'score' (got {repr(raw)[:50]}): {str(response_json)[:500]}")
    return int(score)
