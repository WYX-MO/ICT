"""ALOR 审核优先级排序算法 · 诚实评测。

评测设计原则：
1. 按错误难度分层报告，不让"容易"类掩盖"困难"类的真实表现
2. 消融实验：U-only / C-only / S-only 对比全模型，验证三维融合的价值
3. 权重敏感性分析：多组权重对比，检验结论是否稳健
4. 对比基线：随机抽样（50 次取均值）

C 分量演进（2026-12-07）：
- degree（度中心性）为 v0.1~v0.4 原版，消融中 c_only 总体 0.5% → 根因分析证伪
  （见 analyze_c_component.py）；以 baseline_degree 配置保留在报告中作"改进前"对照。
- tail_rarity（尾部稀有度）为现行默认：总体 99.0%、困难类 100%、fake_code 0→100%。
- 诚实保留：tail_rarity 依赖"合成错误假编码不在图中"的注入机制，有对合成错误
  过拟合的风险（全新正确实体同样 unseen tail），根本解法是外接标准代码表（后续工作）。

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

# ============================================================
# 错误分类
# ============================================================
EASY_TYPES = {"constraint_violation", "spurious_relation"}
HARD_TYPES = {"std_system_mismatch", "fake_code_value"}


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
) -> dict:
    """单次评测，支持权重配置和消融实验。"""
    rng = random.Random(seed)

    correct = [{**t, "is_error": False} for t in base_triples]
    candidates = correct + errors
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
        centrality_mode=centrality_mode,
    )
    k = max(1, int(n_total * review_ratio))
    top_k = select_top_k(scored, ratio=review_ratio)

    # 总体统计
    alor_caught = sum(1 for c in top_k if c.get("is_error"))
    alor_recall = alor_caught / n_errors if n_errors > 0 else 0.0
    alor_precision = alor_caught / k if k > 0 else 0.0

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
    }


# ============================================================
# 主评测流程
# ============================================================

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
    }


def main() -> None:
    print("=" * 70)
    print("ALOR 审核优先级排序算法 · 诚实评测")
    print("=" * 70)

    init_db(DEFAULT_DB)
    base_triples = _load_graph(DEFAULT_DB)
    print(f"\n基准集: {len(base_triples)} 条三元组")

    n_errors = 20
    n_trials = 10
    review_ratio = 0.2

    # ---------- 实验矩阵 ----------
    experiments: dict[str, dict] = {}

    # 1) 现行默认（C=tail_rarity）+ 原版基线（C=degree，改进前，保留对照）+ 消融
    # 2) 权重敏感性（基于现行 C=tail_rarity）
    # 3) C 分量替代设计消融（novelty / tail_rarity 单维 + 全模型对照 + 去C 方案）
    configs = [
        # name, weights, ablation, centrality_mode
        ("default_0.4_0.3_0.3", (0.4, 0.3, 0.3), "none", "tail_rarity"),
        ("baseline_degree",     (0.4, 0.3, 0.3), "none", "degree"),
        ("ablation_u_only",     (1.0, 0.0, 0.0), "u_only", "degree"),
        ("ablation_c_only",     (0.0, 1.0, 0.0), "c_only", "degree"),
        ("ablation_s_only",     (0.0, 0.0, 1.0), "s_only", "degree"),
        ("weights_0.5_0.2_0.3", (0.5, 0.2, 0.3), "none", "tail_rarity"),
        ("weights_0.33_0.34_0.33", (0.33, 0.34, 0.33), "none", "tail_rarity"),
        ("weights_0.5_0.3_0.2", (0.5, 0.3, 0.2), "none", "tail_rarity"),
        ("weights_0.2_0.2_0.6", (0.2, 0.2, 0.6), "none", "tail_rarity"),  # 重冲突度
        # ---- C 替代设计（单维消融：仅新 C 参与排序）----
        ("ablC_novelty_only",    (0.0, 1.0, 0.0), "none", "novelty"),
        ("ablC_tailrarity_only", (0.0, 1.0, 0.0), "none", "tail_rarity"),
        # ---- C 替代设计（全模型对照）----
        ("fullC_novelty",    (0.4, 0.3, 0.3), "none", "novelty"),
        ("fullC_tailrarity", (0.4, 0.3, 0.3), "none", "tail_rarity"),
        # ---- 去掉 C：U-S 二维（保守替代方案）----
        ("noC_0.5_0.0_0.5", (0.5, 0.0, 0.5), "none", "degree"),
    ]

    for name, weights, ablation, c_mode in configs:
        trials = []
        for trial_idx in range(n_trials):
            seed = trial_idx * 7 + 13
            errors = _plant_errors(base_triples, n_errors=n_errors, seed=seed)
            result = _run_single_trial(
                base_triples, errors, review_ratio, seed=seed,
                weights=weights, ablation=ablation, centrality_mode=c_mode,
            )
            trials.append(result)

        agg = _aggregate_trials(trials)
        experiments[name] = {
            "weights": weights,
            "ablation": ablation,
            "centrality_mode": c_mode,
            "summary": agg,
            "per_trial": trials,
        }

        tag = f"[{ablation}]" if ablation != "none" else ""
        ctag = f"[C={c_mode}]" if c_mode != "degree" else ""
        print(f"\n  {name} {tag}{ctag}:")
        print(f"    总体 Recall@{review_ratio:.0%}: {agg['recall_all']}")
        print(f"    容易类 Recall:          {agg['recall_easy']}")
        print(f"    困难类 Recall:          {agg['recall_hard']}")
        print(f"    总体提升: {agg['improvement_all']}x  困难类提升: {agg['improvement_hard']}x")

    # ---------- 汇总报告 ----------
    report = {
        "algorithm": "ALOR (Assessment of Learned Ontology Reliability)",
        "description": (
            "U×C×S 三维加权审核优先级排序。C 分量现行版本为 tail_rarity（尾部稀有度）；"
            "原 degree（度中心性）经根因分析证伪为风险信号，以 baseline_degree 配置保留为改进前对照。"
            "注意：tail_rarity 依赖'错误目标不在图中'的代理信号，对全新的正确实体同样高分，"
            "存在对合成错误过拟合的风险；根本解法为外接标准代码表值校验（S 维度扩展，后续工作）。"
            "当前版本为静态规则排序，无反馈闭环。"
        ),
        "history_snapshots": {
            "v0.3 (51边, C=degree)": "57.0%/困难16%（数字存档于 agent.md 与交付文档历史版本，报告文件已被 v0.4 重跑覆盖）",
            "v0.4 改进前 (348边, C=degree)": "evaluation/active_learning_report_v04_preC_baseline.json",
            "v0.4 现行 (348边, C=tail_rarity)": "本文件 default_* 配置",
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
                "degree": "基线：head/tail 度中心性均值（v0.4 消融证明失效）",
                "novelty": "替代设计A：1 - 度中心性均值（冷门口=缺共识→可疑）",
                "tail_rarity": "替代设计B：1 - min(deg(tail),5)/5（尾部稀有度，假编码=图外节点）",
                "none": "noC_0.5_0.0_0.5：承认 C 不是好信号，U-S 二维替代",
            },
        },
        "experiments": experiments,
    }

    # ---------- 终端总结 ----------
    print("\n" + "=" * 70)
    print("评测总结")
    print("=" * 70)

    default_summary = experiments["default_0.4_0.3_0.3"]["summary"]
    print(f"\n  现行默认 (0.4/0.3/0.3, C=tail_rarity):")
    print(f"    总体 Recall@20%:    {default_summary['recall_all']}")
    print(f"    容易类 Recall:      {default_summary['recall_easy']}  (constraint_violation + spurious_relation)")
    print(f"    困难类 Recall:      {default_summary['recall_hard']}  (std_system_mismatch + fake_code_value)")
    print(f"    总体提升 vs 随机:   {default_summary['improvement_all']}x")
    print(f"    困难类提升 vs 随机: {default_summary['improvement_hard']}x")

    print(f"\n  消融实验:")
    for abl_name in ["ablation_u_only", "ablation_c_only", "ablation_s_only"]:
        s = experiments[abl_name]["summary"]
        print(f"    {abl_name:20s}: 总体 {s['recall_all']}, 困难 {s['recall_hard']}")

    print(f"\n  权重敏感性:")
    for wt_name in ["weights_0.5_0.2_0.3", "weights_0.33_0.34_0.33", "weights_0.5_0.3_0.2", "weights_0.2_0.2_0.6"]:
        s = experiments[wt_name]["summary"]
        print(f"    {wt_name:30s}: 总体 {s['recall_all']}, 困难 {s['recall_hard']}")

    print(f"\n  C 分量替代设计对比:")
    degree_c = experiments["baseline_degree"]["summary"]
    tail_c = experiments["default_0.4_0.3_0.3"]["summary"]
    print(f"    {'现行默认 C=tail_rarity':28s}: 总体 {tail_c['recall_all']}, 困难 {tail_c['recall_hard']}")
    print(f"    {'改进前基线 C=degree':28s}: 总体 {degree_c['recall_all']}, 困难 {degree_c['recall_hard']}")
    for c_name in ["ablC_novelty_only", "ablC_tailrarity_only", "fullC_novelty", "noC_0.5_0.0_0.5"]:
        s = experiments[c_name]["summary"]
        print(f"    {c_name:32s}: 总体 {s['recall_all']}, 困难 {s['recall_hard']}")

    print(f"\n  按错误类型（现行默认 C=tail_rarity）:")
    for etype, stats in default_summary["by_type"].items():
        diff = stats["difficulty"]
        print(f"    [{diff:4s}] {etype:25s}: {stats['recall']:.0%} ({stats['caught']}/{stats['total']})")

    # ---------- 局限性声明 ----------
    print(f"\n  局限性（诚实声明）:")
    print(f"    1. 容易类（约束违反/虚假关系）的 Recall 接近 100%，但这些错误")
    print(f"       仅靠'低置信度 + domain/range 规则'就能识别，三维打分的增量价值有限。")
    print(f"    2. 基线 C=degree 被证伪为风险信号：c_only 总体 Recall {experiments['ablation_c_only']['summary']['recall_all']}。")
    print(f"       度数排序选出的是 hub 边（'Disease' 类节点 deg=60，600/730 的 Top-20% 是'是实体'三元组），")
    print(f"       而合成错误的 fake tail 是图外节点（C=0），C 系统性压低困难类。见 analyze_c_component.py。")
    def _recall_of(exp):
        return experiments[exp]["summary"]["recall_all"]
    print(f"    3. 现行版本 C 已替换为 tail_rarity：相比基线（C=degree），fake_code_value 0%→100%，")
    print(f"       总体 Recall {_recall_of('baseline_degree')} → {_recall_of('default_0.4_0.3_0.3')}，")
    print(f"       困难类 Recall {experiments['baseline_degree']['summary']['recall_hard']} → {experiments['default_0.4_0.3_0.3']['summary']['recall_hard']}。")
    print(f"       但有对合成错误过拟合的风险：它依赖'伪造编码 tail 不在图中'这一注入机制。")
    print(f"       现实中正确的新实体同样 unseen tail → 同样被标记，是'缺佐证'的弱代理。")
    print(f"       根本解法是外接标准代码表校验（属 S 维度扩展），而非用图结构近似——列为后续工作。")
    print(f"    4. 当前版本为静态规则排序，无反馈闭环；未来引入审核反馈更新权重")
    print(f"       和贝叶斯不确定性估计后，困难类 Recall 有望提升。")

    # ---------- 写报告 ----------
    out_path = ROOT / "evaluation" / "active_learning_report.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n报告已写入: {out_path}")


if __name__ == "__main__":
    main()
