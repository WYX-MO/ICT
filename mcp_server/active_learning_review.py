"""本体候选审核优先级排序（Assessment of Learned Ontology Reliability, ALOR）。

核心思想：在低资源场景下，人工审核成本高昂，不可能全量审核所有候选三元组。
本模块对候选三元组打分排序，选出最值得审核的 Top-K，
使有限的人工审核量能捕获最多的本体错误，显著优于随机抽样。

评分公式：score = α * U + β * C + γ * S

C 分量演进链（2026-12-07/08，评测驱动）：
1. degree（度中心性，原始设计）——假设"高度节点出错影响级联"。v0.4 消融证伪：
   c_only 总体 0.5%，度数排序选出的是 hub 类边而非错误（analyze_c_component.py）。
2. tail_rarity（尾部稀有度，12/7 替代）——"图里没有的 tail = 缺共识 → 可疑"。
   对合成伪造码有效（fake_code 0→100%），但 12/8 反例测试证实质疑成立：
   图外但官方码表内真实存在的新码，Top-20% 误报率 **100%**（eval 探针实测）。
3. **值校验接管 + C 默认关闭（现行默认）**——外接 ICD-10 国家临床版 2.0
   （35,862 码）+ ICD-9-CM-3 国家临床版 3.0（13,688 码）码表
   （std_codebook），S 维新增"格式合法但表内不存在"信号（0.9）；去 C 后
   fake_code 召回仍 **49/50（98%）**，不依赖"假码是图外节点"的合成机制，
   反例误报 **0/100**。默认 centrality_mode="none"、权重 (0.5, 0, 0.5)、
   code_validation=True。tail_rarity / degree / novelty 保留为可选对照模式（未删码）。

三分量定义：
  - U (Uncertainty): 抽取置信度越低、标准锚点缺失、支撑证据越少 → 越不确定
  - C (Centrality): 默认关闭（mode="none"）。可选 "tail_rarity"（含码表确认帽
      STD_CONFIRM_CAP）、"degree"、"novelty"——仅用于对照复现。
  - S (Standard conflict): 违反本体约束、标准编码体系不匹配、
      编码值不存在于官方码表（code_validation=True，ICD-10 国家临床版 2.0
      + ICD-9-CM-3 国家临床版 3.0 有表；ATC 无表 → uncovered 不惩罚；
      表缺失自动降级；`SYSTEM:a/b/c` 多码并列逐段判定）。
      已知边界：对"编码真实但挂错疾病"的语义错配无判别力。

**当前版本为静态规则排序**；审核标签 → 权重再估的接口在 `review_feedback.py`
（网格搜索 + 样本量守卫），定位是**离线诊断工具**而非在线自适应：
`evaluation/eval_feedback_loop.py` 在 CMeIE 真实标签上测得留出集 AUROC 中位 +0.0497，
但再估稳定选中已被受控反例证伪的 `tail_rarity`，故 `deploy_recommended=False`、
不接入在线路径。生产库目前 0 条人工复核标签（全 `status='auto'`），
闭环真正生效需要先按"队列 + 随机抽审混合配额"积累标签——只审队列头部会因
"自我出题效应"（标签几乎全是错例）而无法估参。

用法：
  from active_learning_review import score_candidates, select_top_k
  scored = score_candidates(candidates, db_path)   # 默认：U+S 0.5/0.5 + 值校验
  top_k = select_top_k(scored, ratio=0.2)
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from ontology import DEFAULT_DB, SEED_ONTOLOGY, init_db
from std_codebook import get_codebook

# ---------- 权重超参数（可通过评测调优） ----------
# 现行默认（2026-12-08）：去 C + 值校验，权重 (0.5, 0.0, 0.5)——评测 valon_noC（99.5%）。
# 旧默认 (0.4, 0.3, 0.3)+tail_rarity 与 (0.4, 0.3, 0.3)+degree 在评测报告中保留为对照配置。
ALPHA = 0.5  # 不确定性权重
BETA = 0.0   # 中心性权重（默认关闭 C，见 centrality_mode="none"）
GAMMA = 0.5  # 冲突度权重

# ---------- 值校验参数（S 维扩展 + C 维修正，2026-12-08） ----------
# 编码格式合法但不在官方码表 → 冲突度。定 0.9（高于体系错位 0.8、低于硬约束违反 1.0）：
#   伪造值比"挂错体系"更本质——挂错体系的编码仍是真实存在的标准码（可溯源、或为合理建模范式选择），
#   而表内不存在的值没有任何外部依据，作为锚点完全失效。
#   不到 1.0 是因为码表版本滞后可能把真码误判为假（宁可留 0.1 缓冲，与约束违反的确定性区分开）。
VALUE_NOT_IN_STD = 0.9
# tail 被官方码表确认存在时，tail_rarity（"图内无共识"代理信号）封顶值。
# 非 0：外部标准确认 ≠ 文档抽取正确（编码对但挂错疾病仍是错），保留残余可疑度供 U/S 继续排序。
STD_CONFIRM_CAP = 0.2

# ---------- 裸编码形态判定（审查 X-06，2026-12-11） ----------
# "对应标准编码"边的 tail 常是不带体系前缀的裸码。旧逻辑里 check_ref 对不含冒号的
# 引用返回 not_a_code、直接不参与值校验，导致 ZZZ.999 这种"一眼假"的编码只吃到
# U 维（高 conf → 低分），反而排在正常低置信候选之后。补两档：
#   形态合法但表内不存在 → VALUE_NOT_IN_STD(0.9)；
#   明显是编码尝试但形态非法 → CODE_FORMAT_INVALID(0.95)，且置顶不参与加权——
#   "明显错的"不需要靠分数竞争（权重设计问题，非实现 bug）。
CODE_FORMAT_INVALID = 0.95
_ICD10_BARE_RE = re.compile(r"[A-Z]\d{2}(\.\d{1,3})?")
_ICD9_BARE_RE = re.compile(r"\d{2}\.\d{2,4}(X\d+)?")
_CODE_ATTEMPT_RE = re.compile(r"[A-Z][A-Z0-9]*\.?\d+[-/.A-Z0-9]*|\d+\.\d+")


def _bare_code_verdict(tail: str, pred: str, codebook) -> str:
    """裸码 tail 的三态判定：valid / invalid / format_invalid / skip。

    仅对 pred == "对应标准编码" 生效——其余边的 tail 是实体名，不参与码表判定。
    形态合法 → 交码表 check_code（按首字符形态推断体系）；
    含数字的 ASCII 编码样式但两系形态都不符 → format_invalid。
    """
    if pred != "对应标准编码":
        return "skip"
    up = (tail or "").strip().upper()
    if not up or ":" in up:
        return "skip"
    if _ICD10_BARE_RE.fullmatch(up):
        return codebook.check_code("ICD-10", up)
    if _ICD9_BARE_RE.fullmatch(up):
        return codebook.check_code("ICD-9-CM-3", up)
    if _CODE_ATTEMPT_RE.fullmatch(up) and any(c.isdigit() for c in up):
        return "format_invalid"
    return "skip"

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
    mode: str = "none",
    raw_degree: Counter[str] | None = None,
) -> float:
    """计算结构分量 C ∈ [0, 1]（四种模式，用于消融对比）。

    mode="none"（**现行默认**，2026-12-08）：C 关闭，恒返回 0.0。
        值校验接管伪造码检测后，去 C 配置（0.5/0/0.5+val）总体 99.5% ≥ 含 C 配置，
        且摆脱 tail_rarity 的反例误报问题。注意输出侧会把该模式标注为 disabled，
        不与"计算结果为 0"混淆。
    mode="degree"（原版基线，勿动）：
        head/tail 度中心性均值。假设"高度节点的边出错影响大"。
        v0.4 消融证明该假设在本错误模型下失效（见 evaluation/analyze_c_component.py）。
    mode="novelty"（替代设计 A · 反号）：
        1 - 度中心性均值。信号 = 边触碰的是"冷门/图外"节点 → 缺乏共识 → 更可疑。
    mode="tail_rarity"（替代设计 B · 尾部稀有度）：
        1 - min(deg(tail), 5)/5。聚焦 tail（编码/检查/药物等"值"端）在既有图中的
        稀有程度；假编码/图外节点的 tail 度数≈0 → 高分。用原始度数避免
        class 节点（deg=60）把 max 归一化的所有得分压到 <0.32 的问题。
        反例测试证实其会把"图外但码表内真实"的新码全部误报——保留仅作对照。
    """
    if mode == "none":
        return 0.0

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


def compute_conflict(triple: dict, codebook=None) -> float:
    """计算标准冲突度分量 S ∈ [0, 1]。

    信号来源：
    1. 本体约束违反：head_type/tail_type 与种子本体的 domain/range 不匹配
    2. 标准编码体系错位：std_id 前缀与实体类型期望的标准体系不一致
    3. 多标准冲突：同一实体对应多个不同体系的标准编码
    4. 缺失必要锚点：实体类型需要标准编码但 std_ref 为空
    5. （值校验，codebook 提供时）编码格式合法但值不存在于官方码表 → max(S, 0.9)
       仅覆盖有表的体系（当前=ICD-10）；无表/表缺失返回 uncovered → 不惩罚。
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

    # 信号 5: 值校验——格式合法但官方码表中不存在（伪造编码）
    if codebook is not None:
        # 候选的编码引用：std_ref 列表 + tail 本身（"对应标准编码"类边 tail 即编码串）
        refs_to_check = list(std_refs)
        tail = triple.get("tail") or ""
        if ":" in tail and tail not in refs_to_check:
            refs_to_check.append(tail)
        for ref in refs_to_check:
            if codebook.check_ref(ref) == "invalid":
                s_score = max(s_score, VALUE_NOT_IN_STD)
                break
        # 信号 5b（X-06）：裸码 tail——形态合法查表，形态非法给最高软档
        verdict = _bare_code_verdict(tail, pred, codebook)
        if verdict == "invalid":
            s_score = max(s_score, VALUE_NOT_IN_STD)
        elif verdict == "format_invalid":
            s_score = max(s_score, CODE_FORMAT_INVALID)

    return s_score


def score_candidates(
    candidates: list[dict[str, Any]],
    db_path: Path = DEFAULT_DB,
    weights: tuple[float, float, float] = (ALPHA, BETA, GAMMA),
    centrality_mode: str = "none",
    code_validation: bool = True,
) -> list[dict[str, Any]]:
    """对所有候选三元组计算价值分，返回带评分的列表（降序）。

    参数:
        candidates: 候选三元组列表，每个需包含 head/pred/tail/conf/std_ref 等字段
        db_path: 图库路径（用于计算当前图的中心性）
        weights: (α, β, γ) 三维权重。默认 (0.5, 0.0, 0.5)——U+S 二维
            （评测 default_0.5_0.0_0.5 / valon_noC 配置，总体 99.5%）。
        centrality_mode: C 分量模式。**默认 "none"（C 关闭）**——值校验接管伪造码
            检测后，反例测试证实 tail_rarity 会把图外正确新码 100% 误报，且去 C
            配置评测不降反升。"tail_rarity"/"degree"/"novelty" 保留为对照复现模式。
        code_validation: 是否启用外部标准码表值校验（默认 True）。开启后：
            S 维新增"值不存在于官方码表"信号（见 compute_conflict 信号 5）；
            C 维 tail_rarity（仅当启用时）对"被码表确认存在的 tail"封顶
            STD_CONFIRM_CAP（外部标准库即图外共识来源）。
            码表缺失/体系无表时自动降级为 False 行为，不影响接口。

    返回:
        按 score 降序排列的候选列表，每项新增 uncertainty/centrality/conflict/score
        与 centrality_mode 字段。centrality_mode="none" 时 centrality 置为 None 并
        标注 centrality_status="disabled"，避免被误读为"计算结果为 0"。
        code_validation 开启时额外新增 code_check 字段（valid/invalid/uncovered/not_a_code）。
    """
    alpha, beta, gamma = weights
    c_disabled = centrality_mode == "none"
    codebook = get_codebook() if code_validation else None
    if codebook is not None and not codebook.available:
        codebook = None  # 表不可用 → 静默降级为旧行为

    # 加载当前图库，计算中心性与支撑度（C 关闭时仍加载图库：U 的支撑度信号要用）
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
        s = compute_conflict(c, codebook)
        code_check = None
        if codebook is not None:
            code_check = codebook.check_ref(c.get("tail") or "")
            # 码表确认存在 → "图内无共识"代理信号被外部共识反驳，C 封顶
            if (code_check == "valid" and centrality_mode == "tail_rarity"
                    and cent > STD_CONFIRM_CAP):
                cent = STD_CONFIRM_CAP
        score = alpha * u + beta * cent + gamma * s
        # X-06：形态非法的伪码置顶，不跟正常候选比分数（排序键第一位）
        hard_invalid = (codebook is not None and
                        _bare_code_verdict(c.get("tail") or "", c.get("pred") or "",
                                           codebook) == "format_invalid")

        item: dict[str, Any] = {
            **c,
            "uncertainty": round(u, 4),
            "centrality": None if c_disabled else round(cent, 4),
            "centrality_mode": centrality_mode,
            "conflict": round(s, 4),
            "score": round(score, 4),
            "hard_invalid": hard_invalid,
        }
        if c_disabled:
            item["centrality_status"] = "disabled"
        if code_check is not None:
            item["code_check"] = code_check
        scored.append(item)

    scored.sort(key=lambda x: (bool(x.get("hard_invalid")), x["score"]), reverse=True)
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
    # X-05：ratio<=0 的语义是"不审任何一条"，min_k 下限只保护 ratio>0 的情况
    if ratio <= 0:
        return []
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
    c_mode = scored_candidates[0].get("centrality_mode", "degree") if scored_candidates else "none"
    c_disabled = c_mode == "none"

    return {
        "total_candidates": len(scored_candidates),
        "review_batch_size": len(top_k),
        "review_ratio": round(len(top_k) / max(len(scored_candidates), 1), 4),
        # X-06：置顶的形态非法伪码数（不参与加权竞争）
        "pinned_hard_invalid": sum(1 for c in scored_candidates if c.get("hard_invalid")),
        # C 分量状态显式声明：默认 disabled，top_k 中的 centrality=null 表示未参与计算
        "centrality_mode": c_mode,
        "centrality_status": "disabled" if c_disabled else "active",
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
                "centrality": c.get("centrality"),
                "conflict": c["conflict"],
                "code_check": c.get("code_check"),
                "conf": c.get("conf"),
                "std_ref": _parse_std_ref(c.get("std_ref")),
            }
            for c in top_k
        ],
    }
