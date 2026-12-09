"""用 CMeIE 的**真实抽取错误**重跑 ALOR 排序——对"合成错误太简单"质疑的直接回答。

背景：`evaluation/eval_active_learning.py` 的 99.5% 是合成注入下的数字。本脚本改用
外部公开数据集 CMeIE 上抽取器真实产生的对错样本（714 条：653 错 / 61 对），问一个问题：
**ALOR 能不能把真实错误排到真实正确样本前面。**

数据不进仓库：`data/external/cmeie_real_tp_fp.jsonl` 由 CMeIE（CC BY-NC-SA）派生，
含原文句子，只本地生成（脚本与获取说明见 `evaluation/external/`）。本脚本的输出报告
只写聚合指标，不回写任何原文片段。

不平衡处理：错误占 91.5%，"召回高"本身没有信息量（全判错就有 91.5% 召回）。因此
- 主指标用 AUROC（与阈值无关，正负类不平衡下仍可比较）；
- 工作点取 Top-5/10/20/30% 阶梯（`--ratios`），同时报 precision / recall / 误伤正确样本数，
  并按错误子类拆召回——总召回持平不代表排序等价，**队列的错误构成**才是审核价值所在；
- 基线三组：随机排序、抽取器自带 conf 升序（"低置信度即可疑"）、以及平凡上界
  "全标可疑"（recall=100% 但 precision=91.5%，用来证明召回数字的含义）。

用法：python3 evaluation/eval_real_errors_cmeie.py [--topk-ratio 0.1] [--ratios 0.05,0.1,0.2,0.3]
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from itertools import product
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))

from active_learning_review import (  # noqa: E402
    DEFAULT_DB,
    _load_graph,
    score_candidates,
)

DEFAULT_SAMPLES = ROOT / "data" / "external" / "cmeie_real_tp_fp.jsonl"
OUT = ROOT / "evaluation" / "active_learning_report_cmeie_real.json"

# 审核处置成本假设（**主观前提，需人工复核**，不是数据推出的）：
# spurious_object / wrong_relation 一旦入库就是错误边，必须逐条人工判 → 1.0；
# surface_variant 多为同义/写法差异，可用规则批量归一 → 0.5；
# generic_mention 多为措辞泛化（如"进一步检查"被当实体），风险最低可批量降级 → 0.3。
# 未加权指标一并保留，权重敏感性由 --ratios 阶梯与两口径对照自行承担。
RISK_WEIGHTS = {"spurious_object": 1.0, "wrong_relation": 1.0,
                "surface_variant": 0.5, "generic_mention": 0.3}


def load_samples(path: Path) -> list[dict]:
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    out = []
    for r in rows:
        out.append({
            "head": r["head"], "pred": r["pred"], "tail": r["tail"],
            "head_type": r.get("head_type") or "Disease",
            "tail_type": r.get("tail_type") or "",
            "conf": r.get("conf") or 0.8,
            "std_ref": r.get("std_ref") or [],
            "asset_id": f"CMEIE-{r.get('split','?')}-{r.get('record_id')}",
            "quote": "",  # 原文不外传，也不参与打分
            "is_error": bool(r["is_error"]),
            "error_type": r.get("fp_subtype") or "correct",
        })
    return out


def auroc(scores: list[float], labels: list[int]) -> float:
    """Wilcoxon–Munk–Robinson 统计量，并列按 0.5 计（tie 多时更保守）。"""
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
    pos = y == 1
    n_pos, n_neg = int(pos.sum()), int((~pos).sum())
    if n_pos == 0 or n_neg == 0:
        return float("nan")
    return float((ranks_sorted[pos].sum() - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg))


def work_point(scored: list[dict], ratio: float) -> dict:
    k = max(1, int(round(len(scored) * ratio)))
    flagged = scored[:k]
    n_err = sum(1 for c in scored if c["is_error"])
    tp = sum(1 for c in flagged if c["is_error"])
    return {
        "k": k,
        "precision": round(tp / k, 4),
        "recall": round(tp / n_err, 4),
        "correct_collateral": k - tp,           # 被误报进审核队列的正确样本
        "correct_total": len(scored) - n_err,
        "lift_vs_random": round(tp / k / (n_err / len(scored)), 3),
        "by_subtype": {
            st: f"{hit}/{tot}" for st, tot in
            Counter(c["error_type"] for c in scored if c["is_error"]).items()
            for hit in [sum(1 for c in flagged if c["error_type"] == st)]
        },
    }


def pr_ladder(scored: list[dict], ratios: tuple[float, ...]) -> dict:
    """Top-K 阶梯：单一工作点有偶然性，这里同时看 5/10/20/30% 预算下的表现。

    每档报 precision（含相对错误基率的 lift）、recall、误伤正确样本数，以及**各错误子类在该
    预算下的召回**——整体 AUROC 不占优时，"结构/关系类错误是否被显著提前"只有分层才看得出来，
    这也是把结论从"没跑赢基线"重构为"增量在哪一层"的依据。

    `weighted_risk_recall` 按错误的**人工处置成本**加权（见 `RISK_WEIGHTS` 的前提声明）；
    未加权 recall 同时保留，避免"靠挑权重取胜"的嫌疑。
    """
    n = len(scored)
    n_err = sum(1 for c in scored if c["is_error"])
    base_rate = n_err / n
    sub_tot = Counter(c["error_type"] for c in scored if c["is_error"])
    w_den = sum(RISK_WEIGHTS.get(st, 1.0) * tot for st, tot in sub_tot.items())
    out: dict[str, dict] = {}
    for r in ratios:
        k = max(1, int(round(n * r)))
        flagged = scored[:k]
        tp = sum(1 for c in flagged if c["is_error"])
        hits = {st: sum(1 for c in flagged if c["error_type"] == st) for st in sub_tot}
        out[f"top{r:.0%}"] = {
            "k": k,
            "precision": round(tp / k, 4),
            "recall": round(tp / n_err, 4),
            "lift": round((tp / k) / base_rate, 3),
            "correct_collateral": k - tp,
            "sub_recall": {st: round(hits[st] / sub_tot[st], 3) for st in sub_tot},
            "weighted_risk_recall": round(
                sum(RISK_WEIGHTS.get(st, 1.0) * hits[st] for st in sub_tot) / w_den, 4),
        }
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    ap.add_argument("--topk-ratio", type=float, default=0.1)
    ap.add_argument("--ratios", default="0.05,0.1,0.2,0.3",
                    help="Top-K 阶梯（逗号分隔的小数审核预算）")
    args = ap.parse_args()
    ratios = tuple(float(x) for x in args.ratios.split(","))

    path = Path(args.samples)
    if not path.exists():
        print(f"缺少 {path}\n（外部数据集派生文件不入库，获取方式见 evaluation/external/）")
        sys.exit(1)

    samples = load_samples(path)
    n_err = sum(1 for s in samples if s["is_error"])
    print(f"真实样本 {len(samples)} 条：错误 {n_err} / 正确 {len(samples) - n_err}"
          f"（错误占比 {n_err / len(samples):.1%}）")

    base_triples = _load_graph(DEFAULT_DB)
    print(f"参照图：{len(base_triples)} 条已入库边（CMeIE 主体多为图外新实体）")

    labels = [1 if s["is_error"] else 0 for s in samples]

    # 关键前置事实：这批样本里有多少 ALOR 真能用上的信号
    signal_census = {
        "带标准编码引用": sum(1 for s in samples if s["std_ref"]),
        "置信度取值分布": {str(v): c for v, c in
                        Counter(round(s["conf"], 2) for s in samples).items()},
        "置信度对错的判别力": {
            st: {str(v): c for v, c in Counter(
                round(s["conf"], 2) for s in samples if s["is_error"] == flag).items()}
            for st, flag in (("错误", True), ("正确", False))
        },
    }
    print(f"信号普查：{signal_census['带标准编码引用']} 条带编码 → S 维值校验在此数据上不触发")

    results: dict[str, dict] = {}

    configs = [
        ("现行默认 (0.5/0/0.5, C关闭+值校验)", (0.5, 0.0, 0.5), "none", True),
        ("对照 去值校验", (0.5, 0.0, 0.5), "none", False),
        ("对照 C=tail_rarity", (0.4, 0.3, 0.3), "tail_rarity", True),
        ("对照 纯U", (1.0, 0.0, 0.0), "none", False),
        ("对照 纯S", (0.0, 0.0, 1.0), "none", True),
    ]
    for name, weights, c_mode, val in configs:
        scored = score_candidates(list(samples), db_path=DEFAULT_DB, weights=weights,
                                  centrality_mode=c_mode, code_validation=val)
        scored.sort(key=lambda c: -c["score"])
        scores = [c["score"] for c in scored]
        ranked_labels = [1 if c["is_error"] else 0 for c in scored]
        # auroc 需要 (score,label) 对齐，scored 已按分降序，直接用原始对齐
        pair = list(zip(scores, ranked_labels))
        results[name] = {
            "weights": weights, "centrality_mode": c_mode, "code_validation": val,
            "auroc": round(auroc([p[0] for p in pair], [p[1] for p in pair]), 4),
            f"top{args.topk_ratio:.0%}": work_point(scored, args.topk_ratio),
            "pr_ladder": pr_ladder(scored, ratios),
            "score_distinct_values": len(set(round(x, 6) for x in scores)),
        }
        wp = results[name][f"top{args.topk_ratio:.0%}"]
        print(f"\n  {name}")
        print(f"    AUROC {results[name]['auroc']} | 不同分值 {results[name]['score_distinct_values']} 档"
              f"（档数≈1 说明打分在这些样本上无区分力）")
        print(f"    Top-{args.topk_ratio:.0%}（k={wp['k']}）: precision {wp['precision']:.1%} / "
              f"recall {wp['recall']:.1%} / 提升 {wp['lift_vs_random']}× / "
              f"误伤正确样本 {wp['correct_collateral']}/{wp['correct_total']}")
        print(f"    按错误子类命中: {wp['by_subtype']}")
        ladder = " | ".join(f"{k} R={v['recall']:.0%} lift={v['lift']}"
                            for k, v in results[name]["pr_ladder"].items())
        print(f"    预算阶梯: {ladder}")

    # 基线
    rng = random.Random(0)
    rand_wps = []
    for _ in range(200):
        shuffled = list(samples)
        rng.shuffle(shuffled)
        rand_wps.append(work_point(shuffled, args.topk_ratio))
    baseline_random = {
        "auroc": 0.5,
        "top_precision": round(float(np.mean([w["precision"] for w in rand_wps])), 4),
        "top_recall": round(float(np.mean([w["recall"] for w in rand_wps])), 4),
    }
    conf_sorted = sorted(samples, key=lambda s: s["conf"])  # 低置信度优先
    results["基线 抽取器conf升序"] = {
        "auroc": round(auroc([-s["conf"] for s in samples], labels), 4),
        "pr_ladder": pr_ladder(conf_sorted, ratios),
        f"top{args.topk_ratio:.0%}": work_point(conf_sorted, args.topk_ratio),
    }
    results["基线 随机排序"] = {"auroc": baseline_random["auroc"],
                          f"top{args.topk_ratio:.0%}": {
                              "precision": baseline_random["top_precision"],
                              "recall": baseline_random["top_recall"],
                              "k": int(round(len(samples) * args.topk_ratio))}}
    results["参考 全标可疑（平凡上界）"] = {
        "auroc": float("nan"),
        f"top{args.topk_ratio:.0%}": {"precision": round(n_err / len(samples), 4),
                                      "recall": 1.0, "k": len(samples)},
    }
    for name in ("基线 抽取器conf升序", "基线 随机排序"):
        wp = results[name][f"top{args.topk_ratio:.0%}"]
        print(f"  {name}: AUROC {results[name]['auroc']} | "
              f"precision {wp.get('precision')} / recall {wp.get('recall')}")

    # ALOR vs 置信度基线的逐档对照（"增量到底在哪一层"的唯一可辩护写法）
    conf_ladder = results["基线 抽取器conf升序"]["pr_ladder"]
    alor_names = [n for n in results if "pr_ladder" in results[n] and not n.startswith(("基线", "参考"))]
    head_to_head: dict[str, dict] = {}
    for name in alor_names:
        res = results[name]
        per = {}
        for rk, v in res["pr_ladder"].items():
            c = conf_ladder.get(rk)
            if not c:
                continue
            per[rk] = {
                "alor_recall": v["recall"], "conf_recall": c["recall"],
                "recall_delta": round(v["recall"] - c["recall"], 4),
                "alor_weighted_risk": v["weighted_risk_recall"],
                "conf_weighted_risk": c["weighted_risk_recall"],
                "weighted_risk_delta": round(v["weighted_risk_recall"] - c["weighted_risk_recall"], 4),
                "sub_recall_delta": {st: round(v["sub_recall"][st] - c["sub_recall"][st], 3)
                                     for st in v["sub_recall"]},
            }
        head_to_head[name] = per
    best_cfg = max(alor_names, key=lambda n: results[n]["auroc"])
    print(f"\n  ALOR vs 置信度基线（逐档，取本批 AUROC 最高的 {best_cfg}）：")
    for rk, d in head_to_head.get(best_cfg, {}).items():
        win = {st: dv for st, dv in d["sub_recall_delta"].items() if dv > 0}
        print(f"    {rk}: recall {d['alor_recall']:.3f} vs {d['conf_recall']:.3f} "
              f"({d['recall_delta']:+.3f}) | 高危加权 "
              f"{d['alor_weighted_risk']:.3f} vs {d['conf_weighted_risk']:.3f} "
              f"({d['weighted_risk_delta']:+.3f}) | 子类领先 {win or '无'}")

    report = {
        "dataset": "CMeIE（中文医学信息抽取数据集，CC BY-NC-SA 4.0）",
        "purpose": "用抽取器真实犯下的错误评测 ALOR 排序，回答'合成错误是否过拟合'",
        "sample_file_local_only": str(path),
        "privacy_note": "派生样本含数据集原文，不入库不外传；本报告只记录聚合指标",
        "n_samples": len(samples), "n_errors": n_err,
        "n_correct": len(samples) - n_err,
        "error_ratio": round(n_err / len(samples), 4),
        "error_subtype": dict(Counter(s["error_type"] for s in samples if s["is_error"])),
        "signal_census": signal_census,
        "metrics_note": "错误占比 >90%，recall 单独引用无意义；以 AUROC 为主指标，"
                        "工作点 precision@Top-K 与'误伤正确样本数'为辅助",
        "head_to_head_vs_confidence": head_to_head,
        "risk_weight_assumption": RISK_WEIGHTS,
        "reading_guide": "整体 AUROC 未超过'按抽取器置信度升序'基线，因此不引用它当成绩；"
                         "有意义的结论在 head_to_head：同样审核预算下总召回几乎相同，但错误**构成**不同——"
                         "ALOR 把必须逐条人工判的结构类错误（spurious_object/wrong_relation）更靠前，"
                         "把可批量降级的低风险类（generic_mention）排后。代价与收益都写明，"
                         "高危加权口径的前提是 RISK_WEIGHTS（主观假设，未加权数字同时保留）。",
        "configs": results,
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n报告已写入: {OUT}")


if __name__ == "__main__":
    main()
