"""ALOR 审核优先级排序算法 · 诚实评测。

评测设计原则：
1. 按错误难度分层报告，不让"容易"类掩盖"困难"类的真实表现
2. 消融实验：U-only / C-only / S-only 对比全模型，验证三维融合的价值
3. 权重敏感性分析：多组权重对比，检验结论是否稳健
4. 对比基线：随机抽样（50 次取均值）

C 分量演进（2026-12-07/08）：
- degree（度中心性）为 v0.1~v0.4 原版，消融中 c_only 总体 0.5% → 根因分析证伪
  （见 analyze_c_component.py）；以 baseline_degree 配置保留在报告中作"改进前"对照。
- tail_rarity（尾部稀有度）曾为默认：总体 99.0%、困难类 100%、fake_code 0→100%；
  以 legacy_tailrarity_val_off 配置保留对照。
- **现行默认（12/8）：C 关闭（mode="none"）+ S 值校验，权重 (0.5, 0, 0.5)**——
  对应本文件 default_0.5_0.0_0.5 配置（总体 99.5%）。
- 诚实保留：tail_rarity 依赖"合成错误假编码不在图中"的注入机制，有对合成错误
  过拟合的风险（全新正确实体同样 unseen tail）。

值校验实验（2026-12-08）：
- S 维接入外部标准码表（ICD-10 国家临床版 2.0 + ICD-9-CM-3 国家临床版 3.0，
  见 mcp_server/std_codebook.py）：
  "格式合法但表内不存在" → S=0.9；表内确认存在的 tail → tail_rarity C 封顶 0.2。
  ATC 无表 → uncovered 不惩罚（不编造码表）。
  斜杠并列多码（`ICD-9-CM-3:50.22/50.3`）逐段判定，任一段表外即 invalid。
- 新增"表内真实新码"反例探针（probe）：图里没出现过、但官方码表里真实存在的正确编码。
  这是对 tail_rarity 过拟合质疑最直接的检验：val=OFF 应大量误报、val=ON 应降回正常水平；
  并验证 fake_code 在有值校验后能否不依赖 tail_rarity（noC / s_only 配置）被抓到。
- 配置矩阵同时跑 val=False（完整复现旧数字，与快照逐位一致）与 val=True 四组对照。

错误分类（按难度）：
- 规则可判定类（easy）：constraint_violation（domain/range 硬约束违反）、
  spurious_relation（低置信度 + 无标准锚点的虚假关系）
- 需要判断力类（hard）：std_system_mismatch（标准编码体系错位，中等置信度）、
  fake_code_value（编码格式正确但值不存在，高置信度）

输出：evaluation/active_learning_report.json
"""

from __future__ import annotations

import json
import random
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))

from active_learning_review import score_candidates, select_top_k, _load_graph
from ontology import DEFAULT_DB, init_db
from std_codebook import get_codebook

# ============================================================
# 错误分类
# ============================================================
EASY_TYPES = {"constraint_violation", "spurious_relation"}
HARD_TYPES = {"std_system_mismatch", "fake_code_value"}

# 每轮注入的"表内真实新码"反例探针数量（正确但图里未见过，测误报与救回）
N_PROBES = 10


def _build_probe_pool(base_triples: list[dict]) -> list[str]:
    """官方码表内存在、但当前图中从未出现过的 ICD-10 编码（确定性排序）。"""
    bk = get_codebook()
    if not bk.available:
        return []
    in_graph: set[str] = set()
    for t in base_triples:
        tail = t.get("tail") or ""
        if tail.startswith("ICD-10:"):
            in_graph.add(tail.split(":", 1)[1].upper())
        for ref in (t.get("std_ref") or []):
            if isinstance(ref, str) and ref.startswith("ICD-10:"):
                in_graph.add(ref.split(":", 1)[1].upper())
    # 池 = 表内 − 图内（get_codebook 已确保加载）
    pool = [c for c in bk._sorted if c not in in_graph]  # noqa: SLF001 评测内用只读属性
    return pool


def _plant_probes(base_triples: list[dict], pool: list[str], n: int,
                  seed: int = 42) -> list[dict]:
    """构造"全新但正确"探针：图外 unseen tail，但值真实存在于 ICD-10 官方码表。"""
    if not pool:
        return []
    rng = random.Random(seed)
    diseases = sorted({t["head"] for t in base_triples if t.get("head_type") == "Disease"})
    probes = []
    for i in range(min(n, len(pool))):
        code = pool[(seed * 7 + i * 13) % len(pool)]
        probes.append({
            "head": rng.choice(diseases) if diseases else "探针疾病",
            "pred": "对应标准编码", "tail": f"ICD-10:{code}",
            "head_type": "Disease", "tail_type": "Code",
            "asset_id": f"PROBE-{code}",
            "quote": "反例探针：图外但官方码表内真实存在的编码",
            "std_ref": [f"ICD-10:{code}"],
            "conf": rng.uniform(0.80, 0.92), "status": "auto",
            "is_error": False, "error_type": None, "probe": True,
        })
    return probes


# ============================================================
# 合成错误注入（与之前相同）
# ============================================================

def _plant_errors(base_triples: list[dict], n_errors: int = 20, seed: int = 42) -> list[dict]:
    """注入合成错误三元组。"""
    rng = random.Random(seed)
    errors = []

    diseases = [t["head"] for t in base_triples if t.get("head_type") == "Disease"]
    drugs = [t["head"] for t in base_triples if t.get("head_type") == "Drug"]
    # 排序保证可复现：set 迭代顺序依赖 PYTHONHASHSEED，会让同一 seed 跨进程注入不同错误
    all_nodes = sorted({t["head"] for t in base_triples} | {t["tail"] for t in base_triples})

    if not diseases:
        diseases = ["肝细胞癌", "胃癌", "骨折"]
    if not drugs:
        drugs = ["奥沙利铂", "紫杉醇"]
    if not all_nodes:
        all_nodes = ["节点A", "节点B", "节点C"]

    per_type = max(1, n_errors // 4)

    for i in range(per_type):
        disease = rng.choice(diseases)
        fake_atc = f"ATC:A0{i}B"
        errors.append({
            "head": disease, "pred": "对应标准编码", "tail": fake_atc,
            "head_type": "Disease", "tail_type": "Code",
            "asset_id": f"ERROR-STD-{i:03d}",
            "quote": "合成错误：标准体系错位", "std_ref": [fake_atc],
            "conf": rng.uniform(0.7, 0.85), "status": "auto",
            "is_error": True, "error_type": "std_system_mismatch",
        })

    for i in range(per_type):
        drug = rng.choice(drugs) if drugs else f"药物_{i}"
        wrong_target = rng.choice(diseases)
        errors.append({
            "head": drug, "pred": "需检查", "tail": wrong_target,
            "head_type": "Drug", "tail_type": "Disease",
            "asset_id": f"ERROR-CON-{i:03d}",
            "quote": "合成错误：domain/range 约束违反", "std_ref": [],
            "conf": rng.uniform(0.65, 0.80), "status": "auto",
            "is_error": True, "error_type": "constraint_violation",
        })

    for i in range(per_type):
        src = rng.choice(all_nodes)
        dst = rng.choice(all_nodes)
        fake_pred = rng.choice(["禁忌人群", "药物类别", "依据指南"])
        errors.append({
            "head": src, "pred": fake_pred, "tail": dst,
            "head_type": rng.choice(["Disease", "Drug", "Operation"]),
            "tail_type": rng.choice(["Population", "Code", "Guideline"]),
            "asset_id": f"ERROR-FAKE-{i:03d}",
            "quote": "合成错误：虚假关系", "std_ref": [],
            "conf": rng.uniform(0.60, 0.78), "status": "auto",
            "is_error": True, "error_type": "spurious_relation",
        })

    for i in range(per_type):
        disease = rng.choice(diseases)
        fake_code = f"ICD-10:Z{rng.randint(90,99)}.{rng.randint(0,9)}{rng.randint(0,9)}"
        errors.append({
            "head": disease, "pred": "对应标准编码", "tail": fake_code,
            "head_type": "Disease", "tail_type": "Code",
            "asset_id": f"ERROR-CODE-{i:03d}",
            "quote": "合成错误：伪造编码值", "std_ref": [fake_code],
            "conf": rng.uniform(0.80, 0.92), "status": "auto",
            "is_error": True, "error_type": "fake_code_value",
        })

    return errors[:n_errors]


# ============================================================
# 单次评测（支持权重配置和消融模式）
# ============================================================

def _run_single_trial(
    base_triples: list[dict],
    errors: list[dict],
    review_ratio: float = 0.2,
    seed: int = 42,
    weights: tuple[float, float, float] = (0.4, 0.3, 0.3),
    ablation: str = "none",  # "none" | "u_only" | "c_only" | "s_only"
    centrality_mode: str = "degree",  # "degree"(基线) | "novelty" | "tail_rarity"
    probes: list[dict] | None = None,  # "表内真实新码"反例探针（is_error=False）
    code_validation: bool = False,  # S 维值校验开关（False=旧行为逐位一致）
) -> dict:
    """单次评测，支持权重配置、消融实验与值校验对照。"""
    rng = random.Random(seed)

    correct = [{**t, "is_error": False} for t in base_triples]
    candidates = correct + errors + (probes or [])
    n_total = len(candidates)
    n_errors = len(errors)

    # 根据消融模式调整权重
    if ablation == "u_only":
        actual_weights = (1.0, 0.0, 0.0)
    elif ablation == "c_only":
        actual_weights = (0.0, 1.0, 0.0)
    elif ablation == "s_only":
        actual_weights = (0.0, 0.0, 1.0)
    else:
        actual_weights = weights

    scored = score_candidates(
        candidates, db_path=DEFAULT_DB, weights=actual_weights,
        centrality_mode=centrality_mode, code_validation=code_validation,
    )
    k = max(1, int(n_total * review_ratio))
    top_k = select_top_k(scored, ratio=review_ratio)

    # 总体统计
    alor_caught = sum(1 for c in top_k if c.get("is_error"))
    alor_recall = alor_caught / n_errors if n_errors > 0 else 0.0
    alor_precision = alor_caught / k if k > 0 else 0.0

    # 反例探针：正确但图外的新码——被排进 Top-K 即为误报（过拟合质疑的直接度量）
    n_probes = len(probes or [])
    probe_flagged = sum(1 for c in top_k if c.get("probe")) if n_probes else 0

    # 分层统计
    easy_errors = [e for e in errors if e.get("error_type") in EASY_TYPES]
    hard_errors = [e for e in errors if e.get("error_type") in HARD_TYPES]
    easy_caught = sum(1 for c in top_k if c.get("is_error") and c.get("error_type") in EASY_TYPES)
    hard_caught = sum(1 for c in top_k if c.get("is_error") and c.get("error_type") in HARD_TYPES)
    easy_recall = easy_caught / len(easy_errors) if easy_errors else 0.0
    hard_recall = hard_caught / len(hard_errors) if hard_errors else 0.0

    # 随机基线（50 次）
    random_recalls_all = []
    random_recalls_easy = []
    random_recalls_hard = []
    for _ in range(50):
        sample = rng.sample(candidates, min(k, n_total))
        caught_all = sum(1 for c in sample if c.get("is_error"))
        caught_easy = sum(1 for c in sample if c.get("is_error") and c.get("error_type") in EASY_TYPES)
        caught_hard = sum(1 for c in sample if c.get("is_error") and c.get("error_type") in HARD_TYPES)
        random_recalls_all.append(caught_all / n_errors if n_errors > 0 else 0.0)
        random_recalls_easy.append(caught_easy / len(easy_errors) if easy_errors else 0.0)
        random_recalls_hard.append(caught_hard / len(hard_errors) if hard_errors else 0.0)

    def _mean_std(vals):
        m = sum(vals) / len(vals)
        s = (sum((v - m) ** 2 for v in vals) / len(vals)) ** 0.5
        return round(m, 4), round(s, 4)

    r_mean_all, r_std_all = _mean_std(random_recalls_all)
    r_mean_easy, r_std_easy = _mean_std(random_recalls_easy)
    r_mean_hard, r_std_hard = _mean_std(random_recalls_hard)

    # 按错误类型细分
    type_caught: dict[str, list[int, int]] = defaultdict(lambda: [0, 0])
    for c in top_k:
        if c.get("is_error"):
            type_caught[c.get("error_type", "unknown")][0] += 1
    for e in errors:
        type_caught[e.get("error_type", "unknown")][1] += 1

    return {
        "seed": seed,
        "weights": actual_weights,
        "ablation": ablation,
        "centrality_mode": centrality_mode,
        "n_total": n_total,
        "n_errors": n_errors,
        "review_k": k,
        "review_ratio": review_ratio,
        # 总体
        "recall_all": round(alor_recall, 4),
        "precision_all": round(alor_precision, 4),
        "caught_all": alor_caught,
        # 分层
        "recall_easy": round(easy_recall, 4),
        "recall_hard": round(hard_recall, 4),
        "caught_easy": easy_caught, "total_easy": len(easy_errors),
        "caught_hard": hard_caught, "total_hard": len(hard_errors),
        # 随机基线
        "random_recall_all": r_mean_all, "random_std_all": r_std_all,
        "random_recall_easy": r_mean_easy, "random_std_easy": r_std_easy,
        "random_recall_hard": r_mean_hard, "random_std_hard": r_std_hard,
        # 提升倍数
        "improvement_all": round(alor_recall / r_mean_all, 4) if r_mean_all > 0 else 0,
        "improvement_easy": round(easy_recall / r_mean_easy, 4) if r_mean_easy > 0 else 0,
        "improvement_hard": round(hard_recall / r_mean_hard, 4) if r_mean_hard > 0 else 0,
        # 按类型
        "by_type": {
            etype: {"caught": c, "total": t}
            for etype, (c, t) in type_caught.items()
        },
        # 反例探针误报（正确但图外的新码被排进 Top-K）
        "probe_total": n_probes,
        "probe_flagged": probe_flagged,
        "probe_fp_rate": round(probe_flagged / n_probes, 4) if n_probes else 0.0,
    }


# ============================================================
# 主评测流程
# ============================================================

def _mean_std_list(vals: list[float]) -> tuple[float, float]:
    m = sum(vals) / len(vals)
    s = (sum((v - m) ** 2 for v in vals) / len(vals)) ** 0.5
    return round(m, 4), round(s, 4)


def _aggregate_trials(trials: list[dict]) -> dict:
    """汇总多轮试验。"""
    def _agg(key):
        vals = [t[key] for t in trials]
        m = sum(vals) / len(vals)
        s = (sum((v - m) ** 2 for v in vals) / len(vals)) ** 0.5
        return round(m, 4), round(s, 4)

    recall_all_m, recall_all_s = _agg("recall_all")
    recall_easy_m, recall_easy_s = _agg("recall_easy")
    recall_hard_m, recall_hard_s = _agg("recall_hard")
    improvement_all_m, _ = _agg("improvement_all")
    improvement_hard_m, _ = _agg("improvement_hard")

    # 按类型汇总
    type_totals: dict[str, dict] = defaultdict(lambda: {"caught": 0, "total": 0})
    for t in trials:
        for etype, stats in t.get("by_type", {}).items():
            type_totals[etype]["caught"] += stats["caught"]
            type_totals[etype]["total"] += stats["total"]

    by_type = {}
    for etype, stats in type_totals.items():
        by_type[etype] = {
            "total": stats["total"],
            "caught": stats["caught"],
            "recall": round(stats["caught"] / stats["total"], 4) if stats["total"] > 0 else 0,
            "difficulty": "easy" if etype in EASY_TYPES else "hard",
        }

    # 探针误报聚合（val=OFF vs val=ON 的核心对照指标之一）
    probe_flagged = sum(t.get("probe_flagged", 0) for t in trials)
    probe_total = sum(t.get("probe_total", 0) for t in trials)
    fp_rates = [t.get("probe_fp_rate", 0.0) for t in trials]
    probe_fp_m, probe_fp_s = _mean_std_list(fp_rates) if fp_rates else (0.0, 0.0)

    return {
        "recall_all": f"{recall_all_m:.1%} ± {recall_all_s:.1%}",
        "recall_all_mean": recall_all_m,
        "recall_easy": f"{recall_easy_m:.1%} ± {recall_easy_s:.1%}",
        "recall_easy_mean": recall_easy_m,
        "recall_hard": f"{recall_hard_m:.1%} ± {recall_hard_s:.1%}",
        "recall_hard_mean": recall_hard_m,
        "improvement_all": round(improvement_all_m, 2),
        "improvement_hard": round(improvement_hard_m, 2),
        "by_type": by_type,
        "probe_fp_rate": f"{probe_fp_m:.1%} ± {probe_fp_s:.1%}",
        "probe_fp_rate_mean": probe_fp_m,
        "probe_caught": f"{probe_flagged}/{probe_total}",
    }


# ============================================================
# 单体系定向验证（ICD-9-CM-3 手术码表接入后补的证据）
# ============================================================

def _rank_split(candidates: list[dict], weights, c_mode: str, val: bool,
                ratio: float = 0.2) -> tuple[int, int, int, int]:
    """跑一次排序，返回 (伪造码排进TopK, 真实新码排进TopK, 伪造码总数, 真实新码总数)。"""
    scored = score_candidates(candidates, db_path=DEFAULT_DB, weights=weights,
                              centrality_mode=c_mode, code_validation=val)
    top_k = select_top_k(scored, ratio=ratio)
    flagged_fake = sum(1 for c in top_k if c.get("error_type") == "fake_std_code")
    flagged_real = sum(1 for c in top_k if c.get("probe"))
    n_fake = sum(1 for c in candidates if c.get("error_type") == "fake_std_code")
    n_real = sum(1 for c in candidates if c.get("probe"))
    return flagged_fake, flagged_real, n_fake, n_real


def _std_system_probe(bk, system: str, base_triples: list[dict],
                      n_each: int = 25, seed: int = 42) -> dict | None:
    """对单一标准体系做定向验证：表内真实新码会不会被误伤、伪造码能不能判出并排进 Top-K。

    构造不依赖判定结果反推（避免循环论证）：
    - real_new：码表内存在、但当前图中从未出现过的编码，按排序位置确定性取样；
    - fake：把 real_new 的末两位数字加 37 取模改写，形态仍合法（`79.3600 → 79.3637`），
      是否真为表外由码表现场判定——判不出即为前缀语义放行，如实计入漏判。
    三种配置对照：关校验+tail_rarity（12/7 历史默认）、开校验+tail_rarity、
    开校验+C 关闭（现行默认）。
    """
    table = bk._tables.get(system)  # noqa: SLF001
    if not table:
        return None
    sorted_codes = table[1]

    in_graph: set[str] = set()
    for t in base_triples:
        for ref in [t.get("tail") or "", *(t.get("std_ref") or [])]:
            if isinstance(ref, str) and ref.startswith(system + ":"):
                for part in ref.split(":", 1)[1].split("/"):
                    in_graph.add(part.strip().upper())

    pool = [c for c in sorted_codes if c not in in_graph]
    if len(pool) <= n_each:
        return None
    # 跨全表等距取样：只在表尾/某个类目邻域取样会让结论偏窄
    stride = max(1, len(pool) // n_each)
    offset = (seed * 17) % stride
    real_new = pool[offset::stride][:n_each]

    def mutate(code: str) -> str:
        """攻击类目位而非扩展位：改小数点后头两位（`04.0700X031 → 04.44`）。

        只改末位扩展（`04.0700X068`）会被前缀语义判为合法主码的扩展形态，
        那样造出来的不是伪码，测不出判别力。
        """
        root, dot, tail = code.partition(".")
        if not dot or len(tail) < 2 or not tail[:2].isdigit():
            return code
        return f"{root}.{(int(tail[:2]) + 37) % 100:02d}"

    fakes = [m for m in (mutate(code) for code in real_new) if m not in real_new]
    rng = random.Random(seed)
    diseases = sorted({t["head"] for t in base_triples if t.get("head_type") == "Disease"})
    anchor = diseases[0] if diseases else "探针主体"

    candidates = [{**t, "is_error": False} for t in base_triples]
    for code in real_new:
        candidates.append({
            "head": anchor, "pred": "对应标准编码", "tail": f"{system}:{code}",
            "head_type": "Disease", "tail_type": "Code",
            "asset_id": f"PROBE9-{code}", "quote": f"反例探针：图外但{system}码表内真实",
            "std_ref": [f"{system}:{code}"],
            "conf": rng.uniform(0.80, 0.92), "status": "auto",
            "is_error": False, "error_type": None, "probe": True,
        })
    for code in fakes:
        candidates.append({
            "head": anchor, "pred": "对应标准编码", "tail": f"{system}:{code}",
            "head_type": "Disease", "tail_type": "Code",
            "asset_id": f"FAKE9-{code}", "quote": f"合成错误：伪造{system}编码值",
            "std_ref": [f"{system}:{code}"],
            "conf": rng.uniform(0.80, 0.92), "status": "auto",
            "is_error": True, "error_type": "fake_std_code",
        })

    verdicts = {c: bk.check_code(system, c) for c in fakes}
    detectable = sum(1 for v in verdicts.values() if v == "invalid")
    # 造出来的"伪码"其实真在表里（类目改写撞上合法码）——单独计，别把运气算成漏判
    collided = sum(1 for v in verdicts.values() if v == "valid")

    configs = {
        "val_off_tailrarity": ((0.4, 0.3, 0.3), "tail_rarity", False),
        "val_on_tailrarity": ((0.4, 0.3, 0.3), "tail_rarity", True),
        "val_on_noC_default": ((0.5, 0.0, 0.5), "none", True),
    }
    ranking = {}
    for cfg_name, (w, cm, val) in configs.items():
        f_hit, r_hit, n_f, n_r = _rank_split(candidates, w, cm, val)
        ranking[cfg_name] = {
            "fake_ranked_into_topk": f"{f_hit}/{n_f}",
            "real_new_flagged_into_topk": f"{r_hit}/{n_r}",
        }
    print(f"\n  [{system}] 码表 {len(sorted_codes)} 条 | 伪造码判出 {detectable}/{len(fakes)}"
          f"（另 {collided} 条改写后撞上表内合法码、{len(fakes) - detectable - collided} 条因前缀语义放行）")
    for cfg_name, r in ranking.items():
        print(f"    {cfg_name:22s}: 伪造码排进 {r['fake_ranked_into_topk']:>7s} | "
              f"真实新码误伤 {r['real_new_flagged_into_topk']:>7s}")

    return {
        "system": system,
        "table_entries": len(sorted_codes),
        "in_graph_codes": len(in_graph),
        "n_real_new_probes": len(real_new),
        "n_fake_probes": len(fakes),
        "fake_detected_by_codebook": detectable,
        "fake_collided_with_real": collided,
        "fake_prefix_slippage": len(fakes) - detectable - collided,
        "ranking": ranking,
    }


def main() -> None:
    print("=" * 70)
    print("ALOR 审核优先级排序算法 · 诚实评测")
    print("=" * 70)

    init_db(DEFAULT_DB)
    base_triples = _load_graph(DEFAULT_DB)
    print(f"\n基准集: {len(base_triples)} 条三元组")

    # 值校验码表状态 + 反例探针池
    bk = get_codebook()
    probe_pool = _build_probe_pool(base_triples)
    print(f"码表: {bk.coverage_summary()['covered_systems']} "
          f"ICD-10 entries={len(bk._sorted)} | 反例探针池: {len(probe_pool)} 个表内新码")  # noqa: SLF001

    print("\n" + "=" * 70)
    print("单体系定向验证（各码表独立测：判出率 / 排序有效性 / 真实新码误伤）")
    print("=" * 70)
    system_probes = {}
    for sys_name in ("ICD-10", "ICD-9-CM-3"):
        res = _std_system_probe(bk, sys_name, base_triples)
        if res:
            system_probes[sys_name] = res

    n_errors = 20
    n_trials = 10
    review_ratio = 0.2

    # ---------- 实验矩阵 ----------
    experiments: dict[str, dict] = {}

    # 配置元组扩展为 (name, weights, ablation, centrality_mode, code_validation)
    # 旧配置全部 val=False 复现历史数字（与 tail_rarity 快照对照）；
    # 值校验四组：tail_rarity+val / degree+val / noC+val / s_only+val（归因 fake_code）
    configs = [
        # ---- 现行默认（2026-12-08）：C 关闭 + 值校验，权重 (0.5, 0, 0.5) ----
        ("default_0.5_0.0_0.5", (0.5, 0.0, 0.5), "none", "none", True),
        # ---- 历史配置（code_validation=False，逐位复现旧数字）----
        ("legacy_tailrarity_val_off", (0.4, 0.3, 0.3), "none", "tail_rarity", False),  # 12/7 默认
        ("baseline_degree",     (0.4, 0.3, 0.3), "none", "degree", False),
        ("ablation_u_only",     (1.0, 0.0, 0.0), "u_only", "degree", False),
        ("ablation_c_only",     (0.0, 1.0, 0.0), "c_only", "degree", False),
        ("ablation_s_only",     (0.0, 0.0, 1.0), "s_only", "degree", False),
        ("weights_0.5_0.2_0.3", (0.5, 0.2, 0.3), "none", "tail_rarity", False),
        ("weights_0.33_0.34_0.33", (0.33, 0.34, 0.33), "none", "tail_rarity", False),
        ("weights_0.5_0.3_0.2", (0.5, 0.3, 0.2), "none", "tail_rarity", False),
        ("weights_0.2_0.2_0.6", (0.2, 0.2, 0.6), "none", "tail_rarity", False),  # 重冲突度
        # ---- C 替代设计（单维消融：仅新 C 参与排序）----
        ("ablC_novelty_only",    (0.0, 1.0, 0.0), "none", "novelty", False),
        ("ablC_tailrarity_only", (0.0, 1.0, 0.0), "none", "tail_rarity", False),
        # ---- C 替代设计（全模型对照）----
        ("fullC_novelty",    (0.4, 0.3, 0.3), "none", "novelty", False),
        ("fullC_tailrarity", (0.4, 0.3, 0.3), "none", "tail_rarity", False),
        # ---- 去掉 C：U-S 二维（保守替代方案）----
        ("noC_0.5_0.0_0.5", (0.5, 0.0, 0.5), "none", "degree", False),
        # ---- 值校验实验（2026-12-08）----
        ("valon_tailrarity", (0.4, 0.3, 0.3), "none", "tail_rarity", True),   # 实验组
        ("valon_degree",     (0.4, 0.3, 0.3), "none", "degree", True),       # 旧C + 值校验
        ("valon_noC",        (0.5, 0.0, 0.5), "none", "degree", True),       # 去C + 值校验
        ("valon_s_only",     (0.0, 0.0, 1.0), "s_only", "tail_rarity", True),  # 纯S+值校验归因
        # 注：valon_noC 与现行默认 default_0.5_0.0_0.5 评分等价（β=0 时 degree/none 无差），
        # 保留两组数字以证明"C 关闭"与"C 权重归零"给出同一结果。
    ]

    for name, weights, ablation, c_mode, val in configs:
        trials = []
        for trial_idx in range(n_trials):
            seed = trial_idx * 7 + 13
            errors = _plant_errors(base_triples, n_errors=n_errors, seed=seed)
            probes = _plant_probes(base_triples, probe_pool, N_PROBES, seed=seed + 1000)
            result = _run_single_trial(
                base_triples, errors, review_ratio, seed=seed,
                weights=weights, ablation=ablation, centrality_mode=c_mode,
                probes=probes, code_validation=val,
            )
            trials.append(result)

        agg = _aggregate_trials(trials)
        experiments[name] = {
            "weights": weights,
            "ablation": ablation,
            "centrality_mode": c_mode,
            "code_validation": val,
            "summary": agg,
            "per_trial": trials,
        }

        tag = f"[{ablation}]" if ablation != "none" else ""
        ctag = f"[C={c_mode}]" if c_mode != "degree" else ""
        vtag = "[值校验]" if val else ""
        print(f"\n  {name} {tag}{ctag}{vtag}:")
        print(f"    总体 Recall@{review_ratio:.0%}: {agg['recall_all']}")
        print(f"    容易类 Recall:          {agg['recall_easy']}")
        print(f"    困难类 Recall:          {agg['recall_hard']}")
        print(f"    总体提升: {agg['improvement_all']}x  困难类提升: {agg['improvement_hard']}x")
        print(f"    新码探针误报率:         {agg['probe_fp_rate']} ({agg['probe_caught']})")

    # ---------- 汇总报告 ----------
    report = {
        "algorithm": "ALOR (Assessment of Learned Ontology Reliability)",
        "description": (
            "U×S 加权审核优先级排序（2026-12-08 起默认 C 关闭）。演进链："
            "C=degree 消融证伪 → C=tail_rarity 对合成错误有效但反例测试证实"
            "'图外正确新码 100% 误报' → 外接官方码表做 S 值校验"
            "（std_codebook，纯 stdlib 解析：ICD-10 国家临床版 2.0 共 35,862 条 + "
            "ICD-9-CM-3 国家临床版 3.0 共 13,688 条；表内不存在 → S=max(S,0.9)；"
            "ATC 仍无官方表 → uncovered 不惩罚），伪造码检测不再依赖图结构代理，"
            "去 C 配置成为最优（default_0.5_0.0_0.5）。"
            "tail_rarity/degree/novelty 保留为对照模式（legacy_*、valon_* 配置）；"
            "val=False 对照组完整复现旧行为。probe 指标='表内真实新码'反例被 Top-K 误报比率。"
            "两套体系另有 system_probes 定向验证（判出率/排序有效性/真实新码误伤各算各的）。"
            "当前版本为静态规则排序，无反馈闭环。"
        ),
        "history_snapshots": {
            "v0.3 (51边, C=degree)": "57.0%/困难16%（数字存档于 agent.md 与交付文档历史版本，报告文件已被 v0.4 重跑覆盖）",
            "v0.4 改进前 (348边, C=degree)": "evaluation/active_learning_report_v04_preC_baseline.json",
            "v0.4 值校验前 (348边, C=tail_rarity)": "evaluation/active_learning_report_v04_tail_rarity_snapshot.json",
            "v0.4 值校验首轮 (C=tail_rarity + 值校验)": "本文件 valon_tailrarity 配置",
            "v0.4 现行 (C 关闭 + S值校验, 0.5/0/0.5)": "本文件 default_0.5_0.0_0.5 配置",
        },
        "experimental_design": {
            "n_base_triples": len(base_triples),
            "n_planted_errors": n_errors,
            "n_trials_per_config": n_trials,
            "review_ratio": review_ratio,
            "error_difficulty_split": {
                "easy": list(EASY_TYPES),
                "hard": list(HARD_TYPES),
            },
            "random_baseline_iterations": 50,
            "centrality_variants": {
                "none": "现行默认：C 关闭。值校验接管伪造码检测后，去 C 不降反升且摆脱反例误报",
                "degree": "基线：head/tail 度中心性均值（v0.4 消融证明失效）",
                "novelty": "替代设计A：1 - 度中心性均值（冷门口=缺共识→可疑）",
                "tail_rarity": "替代设计B：1 - min(deg(tail),5)/5（尾部稀有度，假编码=图外节点）；"
                               "值校验开启时表内确认码封顶 0.2；反例测试证实关校验时新码误报 100%",
            },
            "code_validation": {
                "covered_systems": bk.coverage_summary()["covered_systems"],
                "uncovered_systems": bk.coverage_summary()["uncovered_systems"],
                "icd10_entries": bk.coverage_summary()["icd10_entries"],
                "icd9cm3_entries": bk.coverage_summary()["icd9_entries"],
                "slash_multi_code": "`SYSTEM:a/b/c` 逐段判定，任一段表外即 invalid",
                "s_penalty_value_not_in_std": 0.9,
                "c_tail_confirmed_cap": 0.2,
                "matching": "精确 + 前缀双向（WHO 首发码 ⊂ 国家临床扩展码；"
                            "手术码 4 位核心码 ⊂ 国临版 6 位主码）",
                "n_probes_per_trial": N_PROBES,
                "probe_pool_size": len(probe_pool),
                "fake_space_detectable": "注入伪码空间 Z90-99.10-99 中 83% 被判 invalid"
                                         "（17% 因前缀匹配合法截断形式而漏判）",
            },
        },
        "experiments": experiments,
        "system_probes": system_probes,
    }

    # ---------- 终端总结 ----------
    print("\n" + "=" * 70)
    print("评测总结")
    print("=" * 70)

    default_summary = experiments["default_0.5_0.0_0.5"]["summary"]
    print(f"\n  现行默认 (0.5/0/0.5, C 关闭 + S值校验):")
    print(f"    总体 Recall@20%:    {default_summary['recall_all']}")
    print(f"    容易类 Recall:      {default_summary['recall_easy']}  (constraint_violation + spurious_relation)")
    print(f"    困难类 Recall:      {default_summary['recall_hard']}  (std_system_mismatch + fake_code_value)")
    print(f"    总体提升 vs 随机:   {default_summary['improvement_all']}x")
    print(f"    困难类提升 vs 随机: {default_summary['improvement_hard']}x")
    print(f"    新码探针误报:       {default_summary['probe_fp_rate']} ({default_summary['probe_caught']})")

    print(f"\n  消融实验:")
    for abl_name in ["ablation_u_only", "ablation_c_only", "ablation_s_only"]:
        s = experiments[abl_name]["summary"]
        print(f"    {abl_name:20s}: 总体 {s['recall_all']}, 困难 {s['recall_hard']}")

    print(f"\n  权重敏感性:")
    for wt_name in ["weights_0.5_0.2_0.3", "weights_0.33_0.34_0.33", "weights_0.5_0.3_0.2", "weights_0.2_0.2_0.6"]:
        s = experiments[wt_name]["summary"]
        print(f"    {wt_name:30s}: 总体 {s['recall_all']}, 困难 {s['recall_hard']}")

    print(f"\n  C 分量替代设计对比（均含值校验开关信息）:")
    degree_c = experiments["baseline_degree"]["summary"]
    tail_c = experiments["legacy_tailrarity_val_off"]["summary"]
    print(f"    {'旧默认 C=tail_rarity(关校验)':28s}: 总体 {tail_c['recall_all']}, 困难 {tail_c['recall_hard']}, 新码误报 {tail_c['probe_caught']}")
    print(f"    {'改进前基线 C=degree(关校验)':28s}: 总体 {degree_c['recall_all']}, 困难 {degree_c['recall_hard']}")
    for c_name in ["ablC_novelty_only", "ablC_tailrarity_only", "fullC_novelty", "noC_0.5_0.0_0.5"]:
        s = experiments[c_name]["summary"]
        print(f"    {c_name:32s}: 总体 {s['recall_all']}, 困难 {s['recall_hard']}")

    print(f"\n  按错误类型（现行默认 C 关闭 + 值校验）:")
    for etype, stats in default_summary["by_type"].items():
        diff = stats["difficulty"]
        print(f"    [{diff:4s}] {etype:25s}: {stats['recall']:.0%} ({stats['caught']}/{stats['total']})")

    # ---------- 值校验实验对照 ----------
    print("\n" + "=" * 70)
    print("S 维值校验实验（合成注入均为 ICD-10 形态；ICD-9-CM-3 体系级验证见 system_probes）")
    print("=" * 70)
    print(f"    {'配置':34s} {'总体Recall':>18s} {'困难':>16s} {'fake_code':>11s} {'新码误报':>12s}")
    for cname in ["legacy_tailrarity_val_off", "valon_tailrarity", "valon_degree",
                  "valon_noC", "valon_s_only", "default_0.5_0.0_0.5"]:
        e = experiments[cname]
        s = e["summary"]
        fc = s["by_type"].get("fake_code_value", {}).get("recall", 0)
        print(f"    {cname:34s} {s['recall_all']:>18s} {s['recall_hard']:>16s} "
              f"{fc:>10.0%} {s['probe_fp_rate']:>12s}")

    # ---------- 局限性声明 ----------
    print(f"\n  局限性（诚实声明）:")
    print(f"    1. 容易类（约束违反/虚假关系）的 Recall 接近 100%，但这些错误")
    print(f"       仅靠'低置信度 + domain/range 规则'就能识别，三维打分的增量价值有限。")
    print(f"    2. 基线 C=degree 被证伪为风险信号：c_only 总体 Recall {experiments['ablation_c_only']['summary']['recall_all']}。")
    print(f"       度数排序选出的是 hub 边（'Disease' 类节点 deg=60，600/730 的 Top-20% 是'是实体'三元组），")
    print(f"       而合成错误的 fake tail 是图外节点（C=0），C 系统性压低困难类。见 analyze_c_component.py。")
    def _recall_of(exp):
        return experiments[exp]["summary"]["recall_all"]
    print(f"    3. C 分量演进：degree 证伪（c_only {experiments['ablation_c_only']['summary']['recall_all']}）→")
    print(f"       tail_rarity 接管（fake_code 0→100%，总体 {_recall_of('baseline_degree')} → {_recall_of('legacy_tailrarity_val_off')}）→")
    print(f"       反例测试证实 tail_rarity 会把图外正确新码 {experiments['legacy_tailrarity_val_off']['summary']['probe_caught']} 全部误报 →")
    print(f"       S 值校验接管后 C 默认关闭（default_0.5_0.0_0.5：总体 {experiments['default_0.5_0.0_0.5']['summary']['recall_all']}、")
    print(f"       fake_code {experiments['default_0.5_0.0_0.5']['summary']['by_type'].get('fake_code_value', {}).get('caught', 0)}/50、新码误报 {experiments['default_0.5_0.0_0.5']['summary']['probe_caught']}）。")
    sp = system_probes.get("ICD-10", {})
    sp9 = system_probes.get("ICD-9-CM-3", {})
    print(f"       现行困难类能力不再依赖'假码是图外节点'的合成机制，由官方码表值校验独立支撑。")
    print(f"       定向验证（各体系独立）：ICD-10 伪造码判出 {sp.get('fake_detected_by_codebook', '-')}/{sp.get('n_fake_probes', '-')}，"
          f"ICD-9-CM-3 判出 {sp9.get('fake_detected_by_codebook', '-')}/{sp9.get('n_fake_probes', '-')}；")
    print(f"       两体系在现行默认配置下'图外真实新码'误伤均为 "
          f"{sp9.get('ranking', {}).get('val_on_noC_default', {}).get('real_new_flagged_into_topk', '-')} / "
          f"{sp.get('ranking', {}).get('val_on_noC_default', {}).get('real_new_flagged_into_topk', '-')}。")
    print(f"       已知边界：值校验覆盖 ICD-10 + ICD-9-CM-3（ATC 仍无官方表 → uncovered 不惩罚）；对'编码真实但挂错疾病'")
    print(f"       的语义错配无判别力；伪码空间存在因前缀语义（合法截断形态）的漏判，见 system_probes。")
    print(f"    4. 当前版本为静态规则排序，无反馈闭环；未来引入审核反馈更新权重")
    print(f"       和贝叶斯不确定性估计后，困难类 Recall 有望提升。")

    # ---------- 写报告 ----------
    out_path = ROOT / "evaluation" / "active_learning_report.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n报告已写入: {out_path}")


if __name__ == "__main__":
    main()
