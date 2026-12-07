"""本体候选审核优先级排序（Assessment of Learned Ontology Reliability, ALOR）。

核心思想：在低资源场景下，人工审核成本高昂，不可能全量审核所有候选三元组。
本模块通过「不确定性 × 图中心性 × 标准冲突度」三维加权打分，选出最值得审核的 Top-K 候选，
使有限的人工审核量能捕获最多的本体错误，显著优于随机抽样。

评分公式：score = α * U + β * C + γ * S
  - U (Uncertainty): 抽取置信度越低、标准锚点缺失、支撑证据越少 → 越不确定
  - C (Centrality): 当前版本为 tail_rarity（尾部稀有度）——tail 在既有图中度数越低/越像新节点 → 越缺乏共识佐证 → 越应优先审核。
      原版为度中心性（centrality_mode="degree"），v0.4 评测中被证伪为风险信号（度数排序选出的是 hub 边，
      见 evaluation/analyze_c_component.py），保留仅为复现对照。
      **注意**：tail_rarity 依赖"错误目标不在图中"这一代理信号，对"全新的正确实体"同样高分，
      存在过拟合风险；根本解法是外接标准代码表做值校验（S 维度扩展）。
  - S (Standard conflict): 违反本体约束、标准编码体系不匹配 → 越可能错误

**当前版本为静态规则排序，无反馈闭环**（审核结果不回写调整权重）。
未来可扩展为真正的主动学习：引入审核反馈更新权重、不确定性估计从贝叶斯方法获取等。

用法：
  from active_learning_review import score_candidates, select_top_k
  scored = score_candidates(candidates, db_path)
  top_k = select_top_k(scored, ratio=0.2)
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from ontology import DEFAULT_DB, SEED_ONTOLOGY, init_db

# ---------- 权重超参数（可通过评测调优） ----------
ALPHA = 0.4  # 不确定性权重
BETA = 0.3   # 中心性权重
GAMMA = 0.3  # 冲突度权重

# 标准编码体系与实体类型的对应关系（来自种子本体）
TYPE_TO_STD_SYSTEM: dict[str, str] = {
    "Disease": "ICD-10",
    "Operation": "ICD-9-CM-3",
    "Drug": "ATC",
}

# 种子本体中的关系模式约束（domain/range）
RELATION_CONSTRAINTS: dict[str, dict[str, str]] = SEED_ONTOLOGY["relations"]


def _load_graph(db_path: Path) -> list[dict[str, Any]]:
    """从图库加载所有三元组。"""
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, head, pred, tail, head_type, tail_type, asset_id, "
            "quote, std_ref, ontology_version, conf, reviewer, status "
            "FROM triples"
        ).fetchall()
    return [dict(r) for r in rows]


def _compute_degree_centrality(triples: list[dict]) -> dict[str, float]:
    """计算所有节点的度中心性（无向图，入度+出度）。"""
    degree: Counter[str] = Counter()
    for t in triples:
        degree[t["head"]] += 1
        degree[t["tail"]] += 1
    if not degree:
        return {}
    max_deg = max(degree.values())
    return {node: deg / max_deg for node, deg in degree.items()}


def _compute_raw_degree(triples: list[dict]) -> Counter[str]:
    """原始度数计数（供 tail_rarity 等模式使用，避免 max 归一化压缩区分力）。"""
    degree: Counter[str] = Counter()
    for t in triples:
        degree[t["head"]] += 1
        degree[t["tail"]] += 1
    return degree


def _compute_predicate_support(triples: list[dict]) -> dict[str, int]:
    """统计每个 (head, pred) 对有多少条支撑边（越多越可靠）。"""
    support: Counter[tuple[str, str]] = Counter()
    for t in triples:
        support[(t["head"], t["pred"])] += 1
    return support


def _parse_std_ref(std_ref_raw: str | list | None) -> list[str]:
    """解析 std_ref 字段（可能是 JSON 字符串或列表）。"""
    if not std_ref_raw:
        return []
    if isinstance(std_ref_raw, list):
        return std_ref_raw
    try:
        return json.loads(std_ref_raw)
    except (json.JSONDecodeError, TypeError):
        return []


def compute_uncertainty(triple: dict, predicate_support: dict[tuple[str, str], int]) -> float:
    """计算不确定性分量 U ∈ [0, 1]。

    信号来源：
    1. 抽取置信度：conf 越低 → 越不确定（基础项）
    2. 标准锚点缺失：实体无 std_id → 缺少外部验证信号
    3. 支撑稀疏：同类 (head, pred) 的边越少 → 越孤立
    """
    conf = triple.get("conf") or 0.8
    u_base = 1.0 - conf  # [0, 1]

    # 标准锚点缺失惩罚
    std_refs = _parse_std_ref(triple.get("std_ref"))
    u_no_std = 0.0
    if not std_refs:
        head_type = triple.get("head_type") or ""
        # 只有当实体类型通常有标准编码时才惩罚
        if head_type in TYPE_TO_STD_SYSTEM:
            u_no_std = 0.2

    # 支撑稀疏惩罚（同类证据越少越不确定）
    key = (triple["head"], triple["pred"])
    support_count = predicate_support.get(key, 1)
    u_rare = 0.15 * (1.0 - min(support_count, 5) / 5.0)

    return min(u_base + u_no_std + u_rare, 1.0)


def compute_centrality(
    triple: dict,
    degree_centrality: dict[str, float],
    mode: str = "degree",
    raw_degree: Counter[str] | None = None,
) -> float:
    """计算结构分量 C ∈ [0, 1]（三种模式，用于消融对比）。

    mode="degree"（原版基线，勿动）：
        head/tail 度中心性均值。假设"高度节点的边出错影响大"。
        v0.4 消融证明该假设在本错误模型下失效（见 evaluation/analyze_c_component.py）。
    mode="novelty"（替代设计 A · 反号）：
        1 - 度中心性均值。信号 = 边触碰的是"冷门/图外"节点 → 缺乏共识 → 更可疑。
    mode="tail_rarity"（替代设计 B · 尾部稀有度）：
        1 - min(deg(tail), 5)/5。聚焦 tail（编码/检查/药物等"值"端）在既有图中的
        稀有程度；假编码/图外节点的 tail 度数≈0 → 高分。用原始度数避免
        class 节点（deg=60）把 max 归一化的所有得分压到 <0.32 的问题。
    """
    if mode == "novelty":
        c_head = degree_centrality.get(triple["head"], 0.0)
        c_tail = degree_centrality.get(triple["tail"], 0.0)
        return 1.0 - (c_head + c_tail) / 2.0

    if mode == "tail_rarity":
        deg = raw_degree if raw_degree is not None else Counter()
        return 1.0 - min(deg.get(triple["tail"], 0), 5) / 5.0

    # 默认 degree 模式（v0.4 基线行为）
    c_head = degree_centrality.get(triple["head"], 0.0)
    c_tail = degree_centrality.get(triple["tail"], 0.0)
    return (c_head + c_tail) / 2.0


def compute_conflict(triple: dict) -> float:
    """计算标准冲突度分量 S ∈ [0, 1]。

    信号来源：
    1. 本体约束违反：head_type/tail_type 与种子本体的 domain/range 不匹配
    2. 标准编码体系错位：std_id 前缀与实体类型期望的标准体系不一致
    3. 多标准冲突：同一实体对应多个不同体系的标准编码
    4. 缺失必要锚点：实体类型需要标准编码但 std_ref 为空
    """
    pred = triple["pred"]
    head_type = triple.get("head_type") or ""
    tail_type = triple.get("tail_type") or ""
    std_refs = _parse_std_ref(triple.get("std_ref"))

    s_score = 0.0

    # 信号 1: 本体 domain/range 约束检查
    if pred in RELATION_CONSTRAINTS:
        constraint = RELATION_CONSTRAINTS[pred]
        domain = constraint.get("domain", "")
        range_types = constraint.get("range", "").split("/")

        domain_ok = not head_type or head_type in domain.split("/")
        range_ok = not tail_type or any(tail_type == rt or rt.startswith(tail_type) for rt in range_types)

        if not domain_ok or not range_ok:
            s_score = max(s_score, 1.0)  # 硬约束违反 → 最高冲突

    # 信号 2: 标准编码体系与实体类型匹配检查
    if std_refs and head_type in TYPE_TO_STD_SYSTEM:
        expected_system = TYPE_TO_STD_SYSTEM[head_type]
        mismatch_count = 0
        for ref in std_refs:
            if ":" in ref:
                system = ref.split(":")[0]
                if system != expected_system:
                    # 豁免：Disease 可能同时有 ICD-10（诊断）和 ICD-9-CM-3（手术）编码
                    if head_type == "Disease" and system == "ICD-9-CM-3":
                        continue
                    mismatch_count += 1
        if mismatch_count > 0:
            s_score = max(s_score, 0.8)

    # 信号 3: 多标准体系冲突（同一实体出现 2+ 个不同体系）
    if len(std_refs) >= 2:
        systems = {ref.split(":")[0] for ref in std_refs if ":" in ref}
        if len(systems) >= 2:
            # 多种标准体系指向同一实体 → 可能是合理的（如 Disease 有 ICD + ATC）
            # 但如果是相同体系内的不同编码 → 冲突
            same_system_refs = defaultdict(list)
            for ref in std_refs:
                if ":" in ref:
                    sys_name = ref.split(":")[0]
                    same_system_refs[sys_name].append(ref)
            for sys_name, refs in same_system_refs.items():
                if len(refs) >= 2:
                    s_score = max(s_score, 0.7)

    # 信号 4: 应有标准编码但缺失
    if not std_refs and head_type in TYPE_TO_STD_SYSTEM and pred == "对应标准编码":
        # 这条边本身就是"对应标准编码"关系，但没有 std_ref → 矛盾
        s_score = max(s_score, 0.5)

    return s_score


def score_candidates(
    candidates: list[dict[str, Any]],
    db_path: Path = DEFAULT_DB,
    weights: tuple[float, float, float] = (ALPHA, BETA, GAMMA),
    centrality_mode: str = "tail_rarity",
) -> list[dict[str, Any]]:
    """对所有候选三元组计算价值分，返回带评分的列表（降序）。

    参数:
        candidates: 候选三元组列表，每个需包含 head/pred/tail/conf/std_ref 等字段
        db_path: 图库路径（用于计算当前图的中心性）
        weights: (α, β, γ) 三维权重
        centrality_mode: C 分量模式。默认 "tail_rarity"（v0.4 重设计后采用）；
            "degree" 为原版基线（已证伪，保留仅供对照复现）；"novelty" 为消融用替代设计。

    返回:
        按 score 降序排列的候选列表，每项新增 uncertainty/centrality/conflict/score 字段
    """
    alpha, beta, gamma = weights

    # 加载当前图库，计算中心性与支撑度
    existing_triples = _load_graph(db_path)
    degree_cent = _compute_degree_centrality(existing_triples)
    raw_degree = _compute_raw_degree(existing_triples)
    pred_support = _compute_predicate_support(existing_triples)

    # 把候选也加入支撑度统计（候选自身之间的互相支撑）
    for c in candidates:
        key = (c["head"], c["pred"])
        pred_support[key] = pred_support.get(key, 0) + 1

    scored = []
    for c in candidates:
        u = compute_uncertainty(c, pred_support)
        cent = compute_centrality(c, degree_cent, mode=centrality_mode, raw_degree=raw_degree)
        s = compute_conflict(c)
        score = alpha * u + beta * cent + gamma * s

        scored.append({
            **c,
            "uncertainty": round(u, 4),
            "centrality": round(cent, 4),
            "conflict": round(s, 4),
            "score": round(score, 4),
        })

    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored


def select_top_k(
    scored_candidates: list[dict[str, Any]],
    ratio: float = 0.2,
    min_k: int = 1,
    max_k: int | None = None,
) -> list[dict[str, Any]]:
    """选出 Top-K 候选供人工审核。

    参数:
        scored_candidates: score_candidates 的输出（已排序）
        ratio: 选取比例（默认 0.2 = 20%）
        min_k: 最少选几个
        max_k: 最多选几个（可选上限）

    返回:
        Top-K 候选列表
    """
    n = len(scored_candidates)
    k = max(min_k, int(n * ratio))
    if max_k is not None:
        k = min(k, max_k)
    return scored_candidates[:k]


def review_report(
    scored_candidates: list[dict[str, Any]],
    top_k: list[dict[str, Any]],
) -> dict[str, Any]:
    """生成审核报告：Top-K 详情 + 分数分布统计。"""
    all_scores = [c["score"] for c in scored_candidates]
    top_scores = [c["score"] for c in top_k]

    return {
        "total_candidates": len(scored_candidates),
        "review_batch_size": len(top_k),
        "review_ratio": round(len(top_k) / max(len(scored_candidates), 1), 4),
        "score_distribution": {
            "min": round(min(all_scores), 4) if all_scores else 0,
            "max": round(max(all_scores), 4) if all_scores else 0,
            "mean": round(sum(all_scores) / len(all_scores), 4) if all_scores else 0,
        },
        "top_k_score_range": {
            "min": round(min(top_scores), 4) if top_scores else 0,
            "max": round(max(top_scores), 4) if top_scores else 0,
        },
        "top_k": [
            {
                "head": c["head"],
                "pred": c["pred"],
                "tail": c["tail"],
                "score": c["score"],
                "uncertainty": c["uncertainty"],
                "centrality": c["centrality"],
                "conflict": c["conflict"],
                "conf": c.get("conf"),
                "std_ref": _parse_std_ref(c.get("std_ref")),
            }
            for c in top_k
        ],
    }
