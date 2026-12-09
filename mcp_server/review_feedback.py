"""审核标签 → ALOR 权重再估（把"主动学习"从口号变成一段可运行、可证伪的代码）。

现状必须先说清：`mcp_server/server.py` 的 `review_candidate` 已经把**写入侧**做实了
（通过 → `status='gold'`，拒绝 → `status='rejected'`，`reviewer='human'`），但生产图库
`data/kg/knowledge_graph.db` 里 348 条边**全部 `status='auto'`、0 条人工复核**，
也就是说闭环的**读取侧一直空转**——原模块文档里"无反馈闭环"这句是准确的。

本模块补上中间那一环：给定一批 `(候选三元组, 是否确为错误)` 标签，
在权重单纯形上重估 `(α, β, γ)` 与 `centrality_mode`，输出可直接喂给
`score_candidates` 的配置。刻意**不做**在线更新/贝叶斯优化，那属于过度设计：
样本量到不了能稳定估参的量级，网格搜索 + 留出集验证已经把"闭环有没有用"这个问题
回答清楚了（答案由 `evaluation/eval_feedback_loop.py` 给，好坏都写）。

标签定义（与 `review_candidate` 的语义对齐）：
  - `status='rejected'` → 该三元组确为错误 → 正类（可疑），label=1
  - `status='gold'`     → 人工确认正确        → 负类，label=0
最小样本量：`MIN_LABELS` / 每类 `MIN_PER_CLASS`，不足直接拒绝重估（`ok=False` 说明原因），
而不是给一个看起来像结论的数字——小样本上"权重涨了两档"多半是噪声。

用法：
  from review_feedback import labels_from_db, reestimate
  labeled = labels_from_db()
  cfg = reestimate(labeled)        # cfg["ok"]=False 时不要用它的权重
  scored = score_candidates(cands, weights=cfg["weights"], centrality_mode=cfg["centrality_mode"])
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import numpy as np

from active_learning_review import ALPHA, BETA, DEFAULT_DB, GAMMA, score_candidates

# 现行默认（与 active_learning_review 的常量同源，不另设一份）
DEFAULT_WEIGHTS: tuple[float, float, float] = (ALPHA, BETA, GAMMA)
DEFAULT_MODE = "none"
DEFAULT_CODE_VALIDATION = True

MIN_LABELS = 20      # 总标签数下限
MIN_PER_CLASS = 5    # 每一类的标签数下限

# 搜索空间：单纯形步长 0.1（66 个权重组合）× 两种 C 模式。
# 度中心性/新式度模式已被 v0.4 消融证伪（C-only 0.5%），不放进搜索空间——
# 让反馈去挑一个已知无效的模式，是"自动化"最典型的失败方式。
GRID_STEP = 0.1
SEARCH_MODES = ("none", "tail_rarity")


def auroc(scores: list[float], labels: list[int]) -> float:
    """Wilcoxon–Mann–Whitney，并列按 0.5 计（与 `eval_real_errors_cmeie.py` 同口径）。"""
    s = np.asarray(scores, dtype=float)
    y = np.asarray(labels, dtype=int)
    order = np.argsort(s, kind="mergesort")
    s_sorted = s[order]
    ranks = np.empty(len(s), dtype=float)
    i = 0
    while i < len(s_sorted):
        j = i
        while j + 1 < len(s_sorted) and s_sorted[j + 1] == s_sorted[i]:
            j += 1
        ranks[i:j + 1] = (i + j) / 2.0 + 1.0
        i = j + 1
    ranks_sorted = np.empty(len(s), dtype=float)
    ranks_sorted[order] = ranks
    pos, n_pos = y == 1, int((y == 1).sum())
    n_neg = int((y == 0).sum())
    if n_pos == 0 or n_neg == 0:
        return float("nan")
    return float((ranks_sorted[pos].sum() - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg))


def _simplex(step: float = GRID_STEP) -> list[tuple[float, float, float]]:
    """α+β+γ=1 的非负网格（浮点先按整数运算再归一，避免 0.30000000000000004）。"""
    n = round(1.0 / step)
    out: list[tuple[float, float, float]] = []
    for a in range(n + 1):
        for b in range(n + 1 - a):
            c = n - a - b
            out.append((round(a * step, 3), round(b * step, 3), round(c * step, 3)))
    return out


def labels_from_db(db_path: Path = DEFAULT_DB) -> list[dict[str, Any]]:
    """从图库读人工复核结果，转成带 label 的候选（只有 human 复核过的才算标签）。"""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT * FROM triples WHERE reviewer='human' AND status IN ('gold','rejected')"
        ).fetchall()
    except sqlite3.OperationalError:      # 老快照可能没有 reviewer 列
        rows = []
    finally:
        conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["label"] = 1 if d["status"] == "rejected" else 0
        out.append(d)
    return out


def labels_from_jsonl(path: Path, label_field: str = "is_error") -> list[dict[str, Any]]:
    """离线标签源（评测用）：每行一个候选，`label_field` 为布尔真值。"""
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        d["label"] = int(bool(d.get(label_field)))
        out.append(d)
    return out


def score_config(cands: list[dict], weights, mode: str, code_validation: bool,
                 db_path: Path) -> list[float]:
    """按给定配置打分，返回与输入同序的分数列表（score_candidates 会重排，这里回填）。"""
    def key_of(c: dict) -> tuple:
        return (c.get("asset_id", ""), c.get("head", ""), c.get("pred", ""), c.get("tail", ""))

    scored = score_candidates([dict(c) for c in cands], db_path=db_path, weights=weights,
                              centrality_mode=mode, code_validation=code_validation)
    by_key = {key_of(c): c["score"] for c in scored}
    return [by_key[key_of(c)] for c in cands]


def reestimate(
    labeled: list[dict[str, Any]],
    db_path: Path = DEFAULT_DB,
    code_validation: bool = DEFAULT_CODE_VALIDATION,
    modes: tuple[str, ...] = SEARCH_MODES,
    grid_step: float = GRID_STEP,
    top_n: int = 5,
) -> dict[str, Any]:
    """在标签集上网格搜索最优 (α,β,γ,mode)，返回可直接使用的配置与全部诊断信息。

    返回里同时给出**默认配置的自身成绩**（`default_auroc`）与差值，避免"搜出来一个最优"
    被误读成"一定有提升"；并列时按 (none 模式优先, 默认权重优先) 稳定择一，
    保证同输入同输出（不依赖遍历顺序或随机数）。
    """
    labels = [int(c["label"]) for c in labeled]
    n_pos, n_neg = sum(labels), len(labels) - sum(labels)
    if len(labels) < MIN_LABELS or min(n_pos, n_neg) < MIN_PER_CLASS:
        return {
            "ok": False,
            "reason": (f"标签不足：共 {len(labels)} 条（需 ≥{MIN_LABELS}），"
                       f"正类 {n_pos} / 负类 {n_neg}（每类需 ≥{MIN_PER_CLASS}）。"
                       "样本这么小估出来的权重是噪声，不是反馈。"),
            "n_labels": len(labels),
            "fallback": {"weights": DEFAULT_WEIGHTS, "centrality_mode": DEFAULT_MODE},
        }

    results: list[dict[str, Any]] = []
    for mode in modes:
        for w in _simplex(grid_step):
            if w[1] > 0 and mode == "none":
                continue          # β>0 但 C 关闭 → 死配置，不占搜索预算
            if w[1] == 0 and mode != "none":
                continue          # 开着 C 却不给它权重，同理
            scores = score_config(labeled, w, mode, code_validation, db_path)
            results.append({
                "weights": w, "centrality_mode": mode,
                "auroc": auroc(scores, labels),
                "n_score_levels": len(set(round(s, 6) for s in scores)),
            })
    valid = [r for r in results if not np.isnan(r["auroc"])]
    if not valid:
        return {"ok": False, "reason": "标签集中正负类之一为空，AUROC 无定义",
                "fallback": {"weights": DEFAULT_WEIGHTS, "centrality_mode": DEFAULT_MODE}}

    # 稳定排序：AUROC 降序 → C=none 优先 → 与默认权重的 L1 距离小者优先
    def sort_key(r):
        d = sum(abs(a - b) for a, b in zip(r["weights"], DEFAULT_WEIGHTS))
        return (-r["auroc"], r["centrality_mode"] != "none", d)

    valid.sort(key=sort_key)
    best = valid[0]
    base_scores = score_config(labeled, DEFAULT_WEIGHTS, DEFAULT_MODE, code_validation, db_path)
    base = auroc(base_scores, labels)
    return {
        "ok": True,
        "weights": best["weights"],
        "centrality_mode": best["centrality_mode"],
        "code_validation": code_validation,
        "train_auroc": round(best["auroc"], 4),
        "default_auroc_on_same_labels": round(base, 4),
        "train_delta": round(best["auroc"] - base, 4),
        "n_labels": len(labels), "n_pos": n_pos, "n_neg": n_neg,
        "grid_size": len(results),
        "top_alternatives": [{
            "weights": r["weights"], "centrality_mode": r["centrality_mode"],
            "auroc": round(r["auroc"], 4),
            "gap_to_best": round(best["auroc"] - r["auroc"], 4),
        } for r in valid[:top_n]],
        "note": ("train_auroc 是**在同一批标签上拟合又评估**的数字，必然偏高；"
                 "能否推广必须看留出集（见 evaluation/eval_feedback_loop.py）。"),
    }
