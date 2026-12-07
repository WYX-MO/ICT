"""ALOR C（图中心性）分量失效根因分析。

问题：v0.4（348 边）消融实验中 c_only 的总体 Recall 仅 0.5%，
几乎抓不到任何合成错误。本脚本用数据回答两个问题：
1. 假设错了？——"度数高 = 风险高"在错误注入模型下是否成立
2. 实现方式错了？——C 只用既有图算度数，会不会系统性压低/抬高某类三元组

分析内容：
A. 正常三元组 vs 四类合成错误的 head/tail 度数分布对比
B. 错误 tail 的"图外节点（degree=0）"比例
C. 高度数节点排名（看 hub 都是什么）
D. 纯 C 排序 Top-20% 里都是什么三元组（直接解释 c_only≈0）

用法：python evaluation/analyze_c_component.py
"""

from __future__ import annotations

import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))
sys.path.insert(0, str(ROOT / "evaluation"))

from active_learning_review import _load_graph, _compute_degree_centrality, compute_centrality
from ontology import DEFAULT_DB
from eval_active_learning import _plant_errors

ERROR_TYPES = ["constraint_violation", "spurious_relation", "std_system_mismatch", "fake_code_value"]


def _fmt_dist(vals: list[int | float]) -> str:
    if not vals:
        return "n/a"
    return (f"mean={statistics.mean(vals):.3f} median={statistics.median(vals):.1f} "
            f"min={min(vals):.1f} max={max(vals):.1f}")


def main() -> None:
    base = _load_graph(DEFAULT_DB)
    n = len(base)
    degree: Counter[str] = Counter()
    for t in base:
        degree[t["head"]] += 1
        degree[t["tail"]] += 1
    cent = _compute_degree_centrality(base)

    print("=" * 72)
    print(f"C 分量失效根因分析 · v0.4 图（{n} 条边）")
    print("=" * 72)

    # ---------- A. head/tail 度数分布：正常 vs 各错误类型 ----------
    # 用评测同款种子生成错误，聚合多轮
    err_by_type: dict[str, list[dict]] = defaultdict(list)
    for trial_idx in range(10):
        seed = trial_idx * 7 + 13
        for e in _plant_errors(base, n_errors=20, seed=seed):
            err_by_type[e["error_type"]].append(e)

    print("\n【A】三元组端点在既有图中的原始度数分布")
    print(f"  {'组别':24s} {'head 度数':>34s}   {'tail 度数':>34s}")
    print(f"  {'正常(v0.4 边本身)':24s} "
          f"{_fmt_dist([degree[t['head']] for t in base]):>34s}   "
          f"{_fmt_dist([degree[t['tail']] for t in base]):>34s}")
    for et in ERROR_TYPES:
        es = err_by_type[et]
        print(f"  {et:24s} "
              f"{_fmt_dist([degree[e['head']] for e in es]):>34s}   "
              f"{_fmt_dist([degree[e['tail']] for e in es]):>34s}")

    print("\n  → C 得分（head/tail 归一化度中心性均值）对比：")
    print(f"  正常三元组 C:            mean={statistics.mean([compute_centrality(t, cent) for t in base]):.3f}")
    for et in ERROR_TYPES:
        cs = [compute_centrality(e, cent) for e in err_by_type[et]]
        print(f"  {et:26s} C mean={statistics.mean(cs):.3f}")

    # ---------- B. 错误端点是否在图外（degree=0） ----------
    print("\n【B】错误三元组端点 degree=0（全新节点）比例")
    for et in ERROR_TYPES:
        es = err_by_type[et]
        tail_out = sum(1 for e in es if degree.get(e["tail"], 0) == 0)
        head_out = sum(1 for e in es if degree.get(e["head"], 0) == 0)
        print(f"  {et:26s}: tail 图外 {tail_out}/{len(es)} ({tail_out/len(es):.0%}), "
              f"head 图外 {head_out}/{len(es)} ({head_out/len(es):.0%})")

    # ---------- C. 高度数节点排名 ----------
    print("\n【C】既有图度数 Top-15 节点")
    for node, deg in degree.most_common(15):
        print(f"  deg={deg:3d}  cent={cent[node]:.2f}  {node}")

    # ---------- D. 纯 C 排序 Top-20% 里是什么 ----------
    print("\n【D】纯 C 排序（c_only 的机制）：取 10 轮种子汇总 Top-20% 的构成")
    pred_counter: Counter[str] = Counter()
    err_in_topk = 0
    topk_total = 0
    for trial_idx in range(10):
        seed = trial_idx * 7 + 13
        errors = _plant_errors(base, n_errors=20, seed=seed)
        candidates = [{**t, "is_error": False} for t in base] + errors
        k = max(1, int(len(candidates) * 0.2))
        ranked = sorted(candidates, key=lambda c: compute_centrality(c, cent), reverse=True)
        for c in ranked[:k]:
            topk_total += 1
            pred_counter[c["pred"]] += 1
            if c.get("is_error"):
                err_in_topk += 1
    print(f"  Top-20% 中错误占比: {err_in_topk}/{topk_total} ({err_in_topk/topk_total:.1%})")
    print(f"  Top-20% 谓词构成:   {dict(pred_counter.most_common())}")

    # 对照：错误三元组的 head 是否本来就是 hub
    print("\n【E】交叉验证：错误 head 的度数 vs 正常 head 度数")
    all_errs = [e for et in ERROR_TYPES for e in err_by_type[et]]
    print(f"  错误 head 度数: {_fmt_dist([degree[e['head']] for e in all_errs])}")
    print(f"  正常 head 度数: {_fmt_dist([degree[t['head']] for t in base])}")

    print("\n结论判断见终端输出后的报告。")


if __name__ == "__main__":
    main()
