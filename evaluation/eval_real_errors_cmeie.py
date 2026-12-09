"""用 CMeIE 的**真实抽取错误**重跑 ALOR 排序——对"合成错误太简单"质疑的直接回答。

背景：`evaluation/eval_active_learning.py` 的 99.5% 是合成注入下的数字。本脚本改用
外部公开数据集 CMeIE 上抽取器真实产生的对错样本（714 条：653 错 / 61 对），问一个问题：
**ALOR 能不能把真实错误排到真实正确样本前面。**

数据不进仓库：`data/external/cmeie_real_tp_fp.jsonl` 由 CMeIE（CC BY-NC-SA）派生，
含原文句子，只本地生成（脚本与获取说明见 `evaluation/external/`）。本脚本的输出报告
只写聚合指标，不回写任何原文片段。

不平衡处理：错误占 91.5%，"召回高"本身没有信息量（全判错就有 91.5% 召回）。因此
- 主指标用 AUROC（与阈值无关，正负类不平衡下仍可比较）；
- 工作点只取 Top-10%（审核预算 71 条），同时报 precision / recall / 误伤正确样本数；
- 基线三组：随机排序、抽取器自带 conf 升序（"低置信度即可疑"）、以及平凡上界
  "全标可疑"（recall=100% 但 precision=91.5%，用来证明召回数字的含义）。

用法：python3 evaluation/eval_real_errors_cmeie.py [--topk-ratio 0.1]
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


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    ap.add_argument("--topk-ratio", type=float, default=0.1)
    args = ap.parse_args()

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
        "configs": results,
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n报告已写入: {OUT}")


if __name__ == "__main__":
    main()
