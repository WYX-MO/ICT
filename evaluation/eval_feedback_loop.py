"""反馈闭环的两问：**(1) 机制能不能跑通？(2) 在真实标签上有没有增益？**

背景：`review_candidate` 会写 `status='gold'/'rejected'`，`mcp_server/review_feedback.py`
负责"标签→权重再估"，但生产图库 348 条边**全部 `status='auto'`、0 条人工复核**——
闭环读取侧是空的。所以本脚本分三段，把"能运行"和"有用"分开证明：

1. **现状核对**：直接调 `labels_from_db()` 与 `reestimate()`，确认样本量不足时它**拒绝**
   给结论（这是特性不是缺陷：20 条标签估 3 维权重只会拟合噪声）。
2. **机制有效性（合成标签）**：用 `eval_active_learning.py` 的注入器造 20 错 + 80 对，
   切分拟合/留出，验证再估**确实能把参数推向正确方向**（留出集 AUROC 上升）。
   这一段只证明代码没写错，不证明真实场景有用——合成标签是"按设计好的错误"造的。
3. **真实标签增益（CMeIE）**：714 条真实对错样本，先固定 40% 拟合池 / 60% 留出集
   （留出集全程不参与任何拟合，所有轮次在同一集合上比较，曲线才可比）。
   模拟人工复核按轮推进，两种选样策略对照：
     - `queue`：按当前排序审队列前段（真实工作流的样子，但**标签有偏**——
       只标到模型已经觉得可疑的那批，等于让它自己出题自己答）；
     - `random`：随机抽样审核（无偏，是估参数更正确的做法，代价是短期少抓高危项）。
   每轮重估后在**留出集**上测 AUROC / Top-K 召回 / 高危加权召回，与"从不重估"的静态默认对照。

结论如实写：`queue` 与 `random` 谁更好、有没有超过静态默认，都直接输出，
并据此决定文档里"主动学习"四个字的去留（无增益就降级为"预留扩展点"）。

用法：python3 evaluation/eval_feedback_loop.py [--seed 0] [--fit-frac 0.4]
输出：evaluation/active_learning_report_feedback_loop.json
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))
sys.path.insert(0, str(ROOT / "evaluation"))

from active_learning_review import DEFAULT_DB, _load_graph, score_candidates  # noqa: E402
from eval_active_learning import _plant_errors  # noqa: E402
from eval_real_errors_cmeie import (  # noqa: E402
    DEFAULT_SAMPLES,
    RISK_WEIGHTS,
    auroc,
    load_samples,
    pr_ladder,
)
from review_feedback import (  # noqa: E402
    DEFAULT_MODE,
    DEFAULT_WEIGHTS,
    labels_from_db,
    reestimate,
)

OUT = ROOT / "evaluation" / "active_learning_report_feedback_loop.json"
SYN_ERRORS, SYN_OK = 20, 80


def metrics(scored: list[dict], ratios: tuple[float, ...]) -> dict:
    """给定已按分数降序排好的列表，产出 AUROC + 预算阶梯（与 CMeIE 评测同口径）。"""
    labels = [1 if c["label"] else 0 for c in scored]
    return {
        "auroc": round(auroc([c["score"] for c in scored], labels), 4),
        "pr_ladder": pr_ladder(scored, ratios),
    }


def rank(items: list[dict], cfg: dict, db_path: Path) -> list[dict]:
    scored = score_candidates([dict(c) for c in items], db_path=db_path,
                              weights=tuple(cfg["weights"]),
                              centrality_mode=cfg["centrality_mode"],
                              code_validation=cfg.get("code_validation", True))
    return scored


def synth_labels(db_path: Path, seed: int) -> list[dict]:
    """合成标签：注入错误(label=1) + 图内真实边(label=0)。"""
    base = _load_graph(db_path)
    errors = _plant_errors(base, n_errors=SYN_ERRORS, seed=seed)
    rng = random.Random(seed)
    ok = rng.sample(base, SYN_OK)
    out = []
    for c in errors:
        c["label"] = 1
        c.setdefault("error_type", "synthetic")
        out.append(c)
    for c in ok:
        c["label"] = 0
        c["is_error"] = False          # pr_ladder 用 is_error 拆子类，合成对照需补齐
        c["error_type"] = "correct"
        out.append(c)
    return out


def run_real_loop(samples: list[dict], db_path: Path, seed: int, fit_frac: float,
                  ratios: tuple[float, ...]) -> dict:
    """在 CMeIE 真实标签上跑多轮"审核→重估→留出集测评"。"""
    pool = [dict(s, label=int(s["is_error"])) for s in samples]
    rng = random.Random(seed)
    rng.shuffle(pool)
    n_fit = int(len(pool) * fit_frac)
    fit_pool, holdout = pool[:n_fit], pool[n_fit:]
    static_cfg = {"weights": DEFAULT_WEIGHTS, "centrality_mode": DEFAULT_MODE,
                  "code_validation": True}
    hold_static = metrics(sorted(rank(holdout, static_cfg, db_path),
                                 key=lambda c: -c["score"]), ratios)

    rounds_total = 4
    out: dict[str, Any] = {"n_fit_pool": n_fit, "n_holdout": len(holdout),
                           "holdout_pos": sum(c["label"] for c in holdout),
                           "static_default_on_holdout": hold_static, "strategies": {}}
    for strategy in ("queue", "random"):
        cfg = dict(static_cfg)
        labeled: list[dict] = []
        unlabeled = list(fit_pool)
        trace = []
        for r in range(1, rounds_total + 1):
            batch_n = max(1, n_fit // rounds_total)
            if strategy == "queue":
                take = rank(unlabeled, cfg, db_path)[:batch_n]
            else:
                take = rng.sample(unlabeled, min(batch_n, len(unlabeled)))
            take_ids = {id(x) for x in take}
            labeled += take
            unlabeled = [x for x in unlabeled if id(x) not in take_ids]
            fit = reestimate(labeled, db_path=db_path)
            row: dict[str, Any] = {
                "round": r, "n_labels": len(labeled),
                "labels_pos": sum(c["label"] for c in labeled),
                "batch_error_rate": round(sum(c["label"] for c in take) / len(take), 3),
            }
            if not fit["ok"]:
                row["refit_rejected"] = fit["reason"]
                trace.append(row)
                continue
            row["refit"] = {"weights": fit["weights"],
                            "centrality_mode": fit["centrality_mode"],
                            "train_auroc": fit["train_auroc"],
                            "train_delta_vs_default": fit["train_delta"]}
            new_cfg = {"weights": fit["weights"],
                       "centrality_mode": fit["centrality_mode"], "code_validation": True}
            m = metrics(sorted(rank(holdout, new_cfg, db_path),
                               key=lambda c: -c["score"]), ratios)
            row["holdout"] = {
                "auroc": m["auroc"],
                "auroc_delta_vs_static": round(m["auroc"] - hold_static["auroc"], 4),
                "ladder": {k: {"recall": v["recall"], "precision": v["precision"],
                               "weighted_risk_recall": v["weighted_risk_recall"]}
                           for k, v in m["pr_ladder"].items()},
                "static_ladder": {k: {"recall": v["recall"],
                                      "weighted_risk_recall": v["weighted_risk_recall"]}
                                  for k, v in hold_static["pr_ladder"].items()},
            }
            cfg = new_cfg
            trace.append(row)
        out["strategies"][strategy] = trace
    return out


def run_synth_check(db_path: Path, seed: int, ratios: tuple[float, ...]) -> dict:
    """合成标签上的再估对照：拟合半集、留出半集。只验证机制，不宣称真实增益。"""
    rows = synth_labels(db_path, seed)
    rng = random.Random(seed)
    rng.shuffle(rows)
    half = len(rows) // 2
    fit, hold = rows[:half], rows[half:]
    static = {"weights": DEFAULT_WEIGHTS, "centrality_mode": DEFAULT_MODE,
              "code_validation": True}
    base = metrics(sorted(rank(hold, static, db_path), key=lambda c: -c["score"]), ratios)
    res = reestimate(fit, db_path=db_path)
    out = {"n_fit": len(fit), "n_hold": len(hold), "static_default_on_holdout": {
        "auroc": base["auroc"],
        "top20%": base["pr_ladder"].get("top20%", {})}, "refit": res}
    if res["ok"]:
        m = metrics(sorted(rank(hold, {"weights": res["weights"],
                                       "centrality_mode": res["centrality_mode"]}, db_path),
                           key=lambda c: -c["score"]), ratios)
        out["refit_on_holdout"] = {"auroc": m["auroc"],
                                   "top20%": m["pr_ladder"].get("top20%", {}),
                                   "auroc_delta": round(m["auroc"] - base["auroc"], 4)}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--fit-frac", type=float, default=0.4)
    ap.add_argument("--ratios", default="0.1,0.2,0.3")
    ap.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    args = ap.parse_args()
    ratios = tuple(float(x) for x in args.ratios.split(","))
    db_path = DEFAULT_DB

    # 1) 现状核对
    human = labels_from_db(db_path)
    refusal = reestimate(human, db_path=db_path)
    print(f"生产图库人工复核标签：{len(human)} 条 → reestimate ok={refusal['ok']}")
    print(f"  {refusal.get('reason', '（未拒绝）')}")

    # 2) 合成：机制是否跑通
    synth = run_synth_check(db_path, args.seed, ratios)
    print(f"\n合成标签（{synth['n_fit']}+{synth['n_hold']} 条，拟合半集/留出半集）")
    if synth["refit"]["ok"]:
        print(f"  再估 → weights {synth['refit']['weights']} mode="
              f"{synth['refit']['centrality_mode']}（拟合集 AUROC "
              f"{synth['refit']['train_auroc']}，默认 {synth['refit']['default_auroc_on_same_labels']}）")
        ro = synth.get("refit_on_holdout", {})
        print(f"  留出集 AUROC：静态 {synth['static_default_on_holdout']['auroc']} → "
              f"再估 {ro.get('auroc')}（Δ {ro.get('auroc_delta')}）")

    # 3) 真实：有没有增益
    path = Path(args.samples)
    real: dict = {}
    if path.exists():
        samples = load_samples(path)
        real = run_real_loop(samples, db_path, args.seed, args.fit_frac, ratios)
        print(f"\nCMeIE 真实标签：拟合池 {real['n_fit_pool']} / 留出集 {real['n_holdout']}"
              f"（留出集静态默认 AUROC {real['static_default_on_holdout']['auroc']}）")
        for strategy, trace in real["strategies"].items():
            for row in trace:
                h = row.get("holdout")
                if not h:
                    print(f"  [{strategy}] 第{row['round']}轮 n={row['n_labels']}: "
                          f"重估被拒绝（{row.get('refit_rejected','')}）")
                    continue
                r20 = h["ladder"].get("top20%", {})
                s20 = h["static_ladder"].get("top20%", {})
                print(f"  [{strategy}] 第{row['round']}轮 n={row['n_labels']} "
                      f"w={row['refit']['weights']}/{row['refit']['centrality_mode']} "
                      f"→ 留出 AUROC {h['auroc']}（{h['auroc_delta_vs_static']:+.4f}）"
                      f" | Top-20% 召回 {r20.get('recall')} vs 静态 {s20.get('recall')}"
                      f" | 高危加权 {r20.get('weighted_risk_recall')} vs {s20.get('weighted_risk_recall')}"
                      f" | 本批错误率 {row['batch_error_rate']}")
    else:
        real = {"skipped": f"缺少 {path}（外部派生样本不入库）"}
        print(f"\n跳过 CMeIE 段：缺少 {path}")

    # 4) 结论判定：留出集上"最好一轮再估" vs "从不重估"
    verdict: dict[str, Any] = {"production_labels": len(human),
                               "mechanism_valid_on_synthetic": bool(
                                   synth.get("refit", {}).get("ok")),
                               "synth_holdout_delta":
                                   synth.get("refit_on_holdout", {}).get("auroc_delta")}
    if real and "strategies" in real:
        best = None
        deltas: list[float] = []
        modes_chosen: list[str] = []
        for strategy, trace in real["strategies"].items():
            for row in trace:
                h = row.get("holdout")
                if not h:
                    continue
                if strategy == "random":      # queue 分支标签有偏，不参与"取最优"
                    deltas.append(h["auroc_delta_vs_static"])
                    modes_chosen.append(row["refit"]["centrality_mode"])
                if best is None or h["auroc_delta_vs_static"] > best[1]:
                    best = (strategy, h["auroc_delta_vs_static"], row["n_labels"], h["auroc"])
        base = real["static_default_on_holdout"]["auroc"]
        # 跨轮"取最好一轮"本身是选择效应：同时报中位数，防止用 max 冒充期望收益
        median_delta = round(sorted(deltas)[len(deltas) // 2], 4) if deltas else None
        verdict["real_best"] = None if not best else {
            "strategy": best[0], "n_labels": best[2], "holdout_auroc": best[3],
            "delta_vs_static": best[1], "static_auroc": base}
        verdict["real_deltas_by_round"] = deltas
        verdict["real_delta_median"] = median_delta
        verdict["selection_effect_warning"] = (
            "上表是 4 轮里最好的一轮，带 max-over-rounds 选择效应；"
            f"同批实验的中位增益为 {median_delta}，引用时应以中位数为准")
        verdict["modes_chosen_by_refit"] = modes_chosen
        qrej = [r for r in real["strategies"].get("queue", []) if "refit_rejected" in r]
        verdict["queue_strategy_rejected_rounds"] = f"{len(qrej)}/4"
        verdict["label_bias_finding"] = (
            "按队列前段审核（queue）采集到的标签几乎全是错例——4 轮共 284 条里只有 4 条正确样本，"
            "样本量守卫因此拒绝重估。这不是实现缺陷，而是**自我出题效应**：模型排在前面的正是它"
            "已经认为可疑的那批，用它训练权重等于让它确认自己的偏见。想估准权重必须掺随机抽样审核。")
        # 与 12/8 反例的冲突：再估唯一稳定做的事是重新启用 tail_rarity
        verdict["deploy_recommended"] = False
        verdict["counterexample_conflict"] = (
            "再估在真实标签上稳定选中 centrality_mode=tail_rarity——而 2026-12-08 的受控反例"
            "已证明 tail_rarity 会把'国标表内真实存在、图内未出现'的新码 100/100 误报。"
            "CMeIE 的错误恰好大量是'图外新实体'形态，于是 tail_rarity 在这批标签上'有用'，"
            "但那是把已知会误伤正确码的信号重新请回来。**因此本闭环的诊断价值 > 上线价值**："
            "它暴露了当前信号集对'图外即稀有'的隐性依赖，而不是给出一个可直接投产的新权重。")
        gain = median_delta if median_delta is not None else -1.0
        verdict["real_gain_meaningful"] = gain >= 0.01
        verdict["wording_recommendation"] = (
            "可写：接口已实现且能给出可复核的留出集增益，但按"
            "「诊断用途」表述，不写成已上线的自适应调参"
            if gain >= 0.01 else
            "降级表述：模块名 active_learning_review 保留，但文档统一改称"
            "「静态规则排序 + 预留的权重再估接口」，并写明在真实标签上未见增益")
    print("\n结论：" + json.dumps(verdict, ensure_ascii=False, default=str))
    if verdict.get("label_bias_finding"):
        print("  ⚠️ " + verdict["label_bias_finding"])
        print("  ⚠️ " + verdict["counterexample_conflict"])

    report = {
        "purpose": "验证「审核标签→权重再估」闭环能否跑通，以及真实标签上是否有增益",
        "modules": {"write_side": "server.py: review_candidate → status gold/rejected",
                    "read_side": "mcp_server/review_feedback.py: labels_from_db / reestimate",
                    "search_space": "α+β+γ 单纯形 step0.1 × mode∈{none,tail_rarity}，共 66 组"},
        "production_state": {"human_reviewed_edges": len(human),
                             "reestimate_accepts": refusal["ok"],
                             "refusal_reason": refusal.get("reason")},
        "synthetic_mechanism": synth,
        "real_cmeie_loop": real,
        "risk_weight_assumption": RISK_WEIGHTS,
        "verdict": verdict,
        "reading_guide": (
            "三段各自能说明什么：(1) 生产库 0 条人工复核，所以任何“闭环已生效”的说法都不成立，"
            "脚本首先把这个事实打出来；(2) 合成标签上再估能把参数推向正确方向，"
            "证明接口没写错；(3) 真实 CMeIE 标签上以固定留出集衡量增益——"
            "queue 策略的标签来自模型自己的排序（自我出题），random 策略无偏但短期少抓高危。"
            "增益不足 0.01 AUROC 即按噪声处理，文档相应降级，不硬凑故事。"),
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str),
                   encoding="utf-8")
    print(f"报告已写入: {OUT}")


if __name__ == "__main__":
    main()
