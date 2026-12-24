import math


def normalize_vector(vector: list[float]) -> list[float]:
    values = [float(value) for value in vector]
    if not values:
        raise ValueError("向量不能为空")
    if any(not math.isfinite(value) for value in values):
        raise ValueError("向量包含非有限数值")
    norm = math.sqrt(math.fsum(value * value for value in values))
    if norm == 0:
        raise ValueError("不能归一化零向量")
    return [value / norm for value in values]


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        raise ValueError("向量维度不一致")
    if not left:
        raise ValueError("向量不能为空")
    dot = math.fsum(float(a) * float(b) for a, b in zip(left, right))
    left_norm = math.sqrt(math.fsum(float(a) * float(a) for a in left))
    right_norm = math.sqrt(math.fsum(float(b) * float(b) for b in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return max(-1.0, min(1.0, dot / (left_norm * right_norm)))


def rrf_fuse(
    ranked_lists: list[list[str]],
    *,
    k: int = 60,
    top_n: int | None = None,
) -> list[tuple[str, float]]:
    if k < 0:
        raise ValueError("RRF 的 k 不能为负数")
    scores: dict[str, float] = {}
    best_rank: dict[str, int] = {}
    first_seen: dict[str, int] = {}
    sequence = 0
    for ranked in ranked_lists:
        seen_in_list: set[str] = set()
        for rank, item in enumerate(ranked, start=1):
            if item in seen_in_list:
                continue
            seen_in_list.add(item)
            if item not in first_seen:
                first_seen[item] = sequence
                sequence += 1
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
            best_rank[item] = min(best_rank.get(item, rank), rank)
    ordered = sorted(scores, key=lambda item: (-scores[item], best_rank[item], first_seen[item], item))
    if top_n is not None:
        ordered = ordered[: max(0, top_n)]
    return [(item, scores[item]) for item in ordered]

