"""把 ALOR 的排序输出换算成**可核算的审核工时**——回答评分口径里"业务价值"那一栏。

为什么需要这个脚本：文档里"人工审核成本高、不可能全量审核"目前是叙事，不是数字。
本脚本用真实图库（`data/kg/knowledge_graph.db`，348 条边，全部 `status=auto`、
0 条已人工复核）跑现行默认 ALOR，把"审多少条"换成"多少工时/多少人日"，
并同时给出**这套排序在真实数据上的漏检率**，让节省与风险成对出现，不许只报一边。

三种策略对照（同一批边、同一个人）：
  A 全量逐条审：`n × t_manual`，作为基线，不设预算。
  B 只审 Top-K、其余不看：省下的工时最大，但被排除的 `n-K` 条是**未经检验**，
    不是"已验证正确"——脚本按外部先验错误率给出"预计漏掉多少条错"。
  C 分层处置（推荐口径）：Top-K 逐条、中间层批量规则、长尾按抽检率抽查。
    这是 ALOR 真正该被使用的方式：它不是过滤器，是**队列排序器**。

真实数据锚点（不是本脚本现算的，来自既有报告，引用处写明来源）：
  - 图谱自查：`data/standards_audit.json` 的 6 条 invalid 编码边。本脚本查这 6 条
    在 ALOR 队列里的**名次**，验证"审计发现的问题是否会被排到审核人员眼前"。
    ⚠️ 循环性必须写明：这 6 条是被 S 维的码表值校验发现的，而值校验本身就是 ALOR 的
    打分信号之一，因此"6/6 进 Top-5%"是同义反复，只能证明**链路接上了**，
    不能当"排序准确"的独立证据。对照配置关掉值校验后同 6 条落到队列中后段（本轮实测
    第 195–342 名，Top-10% 内 0 命中），恰好说明它们完全依赖该信号——这条对照比命中率
    本身更有信息量。并列切点对行序敏感，精确名次以 `data/cost_benefit.json` 为准。
  - 真实错误覆盖：`evaluation/active_learning_report_cmeie_real.json` 的 CMeIE 阶梯
    （Top-10/20/30% 总召回 0.106/0.210/0.312）。B/C 策略的漏检估计用这组数字，
    而不是用合成评测的 99.5%——后者衡量的是"规则能否识别它被设计来抓的错误"。

用法：python3 evaluation/cost_benefit_model.py [--top-ratio 0.1] [--mid-ratio 0.3]
输出：data/cost_benefit.json（只含聚合数字与边 id，不含原文片段）
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))

from active_learning_review import (  # noqa: E402
    DEFAULT_DB,
    _load_graph,
    score_candidates,
    select_top_k,
)

OUT = ROOT / "data" / "cost_benefit.json"
AUDIT = ROOT / "data" / "standards_audit.json"
CMEIE = ROOT / "evaluation" / "active_learning_report_cmeie_real.json"


def rel(p: Path) -> str:
    """报告里只写仓库相对路径——绝对路径含本机用户名，进交付包还得再洗一遍。"""
    try:
        return str(Path(p).relative_to(ROOT))
    except ValueError:
        return str(p)

# ---------- 成本假设（**主观前提，需人工复核**，与 RISK_WEIGHTS 同一性质的声明） ----------
# 依据：医学知识图谱三元组审核通常要"回看原文句 + 判定 + 写理由/回写"，取 3 分钟/条为
# 中位口径；批量规则处置（同义归一、泛指降级）一条只需确认规则是否误伤，取 0.4 分钟；
# 抽检每条 1 分钟。8 小时工作制折算人日。这些数字不是从仓库数据推出来的，
# 换成本只需改这里，报告里的相对结论（节省比例随 K 单调变化）不受影响。
T_MANUAL_MIN = 3.0
T_BATCH_MIN = 0.4
T_SPOT_MIN = 1.0
SPOT_CHECK_RATE = 0.10
WORKDAY_HOURS = 8.0

# 外部先验错误率区间：真实开放抽取场景的三元组错误率没有仓库内可测的分母
# （CMeIE 那批是按错误样本采集的，91.5% 不能当总体错误率），因此只按 2%/5%/10%
# 三档敏感性给出"预计漏检条数"，不宣称任一档为事实。
PRIOR_ERROR_RATES = (0.02, 0.05, 0.10)

CONFIGS = [
    ("现行默认 (0.5/0/0.5, C关闭+值校验)", (0.5, 0.0, 0.5), "none", True),
    ("对照 去值校验", (0.5, 0.0, 0.5), "none", False),
    ("对照 C=tail_rarity", (0.4, 0.3, 0.3), "tail_rarity", True),
]


def edge_refs(triple: dict) -> list[str]:
    """一条边的编码引用 = std_ref 列表 + tail 自身（与 audit_std_codes.py 同定义）。"""
    raw = triple.get("std_ref")
    refs = list(raw) if isinstance(raw, list) else json.loads(raw or "[]")
    tail = triple.get("tail") or ""
    if ":" in tail and tail not in refs:
        refs.append(tail)
    return refs


def invalid_edge_ids(db_path: Path) -> dict[int, str]:
    """从 standards_audit.json 声明的 invalid 编码引用反查图库里对应的边 id。"""
    audit = json.loads(AUDIT.read_text(encoding="utf-8"))
    bad_refs = {r["ref"] for r in audit["invalid_refs"]}
    found: dict[int, str] = {}
    for t in _load_graph(db_path):
        hit = [r for r in edge_refs(t) if r in bad_refs]
        if hit:
            found[t["id"]] = ", ".join(hit)
    return found


def tie_block_at(scored: list[dict], k: int) -> dict:
    """Top-K 切点落在多大的并列块里——并列严重时"切在 35 还是 37"是 arbitrary 的。"""
    cut = scored[k - 1]["score"]
    same = [i for i, c in enumerate(scored) if c["score"] == cut]
    return {"cut_score": cut, "block_size": len(same),
            "block_span": [same[0] + 1, same[-1] + 1] if same else []}


def cmeie_recall_at(ratio: float, cfg_name: str | None = None) -> float | None:
    """取 CMeIE 报告里**同名配置**的 Top-K 总召回，作为真实场景覆盖率的经验锚。

    配置名在两个脚本里刻意保持一致（现行默认 / 对照 去值校验 / 对照 C=tail_rarity），
    这样每个配置的漏检估计用的是它自己在真实错误上的实测覆盖率，而不是全部套默认值。
    """
    if not CMEIE.exists():
        return None
    rep = json.loads(CMEIE.read_text(encoding="utf-8"))
    cfg = rep["configs"].get(cfg_name or "") or next(
        (v for k, v in rep["configs"].items() if k.startswith("现行默认")), None)
    if not cfg:
        return None
    for tier, val in cfg.get("pr_ladder", {}).items():
        if tier == f"top{ratio:.0%}":
            return val["recall"]
    return None


def strategy_hours(n: int, k: int, ratio: float, mid_ratio: float) -> dict:
    """三种策略的工时（分钟→小时→人日），以及各自未逐条核验的边数。"""
    k_mid = max(k, int(n * mid_ratio))
    full = n * T_MANUAL_MIN
    top_only = k * T_MANUAL_MIN
    tiered = (k * T_MANUAL_MIN
              + (k_mid - k) * T_BATCH_MIN
              + (n - k_mid) * SPOT_CHECK_RATE * T_SPOT_MIN)
    return {
        "A_全量逐条": {"edges_manual": n, "minutes": round(full, 1),
                     "hours": round(full / 60, 2),
                     "workdays": round(full / 60 / WORKDAY_HOURS, 2)},
        "B_仅审TopK": {"edges_manual": k, "minutes": round(top_only, 1),
                      "hours": round(top_only / 60, 2),
                      "workdays": round(top_only / 60 / WORKDAY_HOURS, 2),
                      "unreviewed_edges": n - k,
                      "hours_saved_vs_A": round((full - top_only) / 60, 2),
                      "time_saved_pct": round((1 - top_only / full) * 100, 1)},
        "C_分层处置": {"edges_manual": k, "edges_batch": k_mid - k,
                      "edges_spot_checked_estimate": round((n - k_mid) * SPOT_CHECK_RATE, 1),
                      "minutes": round(tiered, 1), "hours": round(tiered / 60, 2),
                      "workdays": round(tiered / 60 / WORKDAY_HOURS, 2),
                      "hours_saved_vs_A": round((full - tiered) / 60, 2),
                      "time_saved_pct": round((1 - tiered / full) * 100, 1),
                      "coverage_note": f"Top-{ratio:.0%} 逐条 + "
                                       f"{ratio:.0%}–{mid_ratio:.0%} 批量规则 + "
                                       f"其余按 {SPOT_CHECK_RATE:.0%} 抽检"},
    }


def missed_estimate(n: int, ratio: float, recall: float | None) -> dict:
    """按外部先验错误率 × CMeIE 实测覆盖率，估"这套预算会漏掉多少条真错"。"""
    if recall is None:
        return {"note": "缺少 CMeIE 报告，无法给出经验覆盖率"}
    out = {}
    for p in PRIOR_ERROR_RATES:
        total_err = n * p
        found = total_err * recall
        out[f"错误率{p:.0%}"] = {
            "expected_errors": round(total_err, 1),
            "caught_in_topk": round(found, 1),
            "missed": round(total_err - found, 1),
        }
    out["recall_source"] = "CMeIE 真实抽取错误 Top-K 阶梯（取与本报告同名配置的实测召回）"
    out["recall_at_this_budget"] = recall
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--top-ratio", type=float, default=0.1)
    ap.add_argument("--mid-ratio", type=float, default=0.3)
    args = ap.parse_args()

    db_path = Path(args.db)
    edges = _load_graph(db_path)
    n = len(edges)
    con = sqlite3.connect(db_path)
    status_mix = dict(con.execute("select status, count(*) from triples group by status"))
    con.close()

    bad_ids = invalid_edge_ids(db_path)
    print(f"图库 {n} 条边（状态分布 {status_mix}）；"
          f"审计声明的 invalid 编码落在 {len(bad_ids)} 条边上")
    if status_mix.get("reviewed") or status_mix.get("gold"):
        print("  ⚠️ 已存在人工复核边，本模型基线应为“未复核部分”，请核对")

    configs_out: dict[str, dict] = {}
    for name, weights, c_mode, val in CONFIGS:
        scored = score_candidates(list(edges), db_path=db_path, weights=weights,
                                  centrality_mode=c_mode, code_validation=val)
        ranks = {c["id"]: i + 1 for i, c in enumerate(scored)}
        hit_rows = [{"edge_id": eid, "bad_ref": ref, "rank": ranks.get(eid),
                     "in_top10": (ranks.get(eid) or 0) <= n * 0.1,
                     "in_top20": (ranks.get(eid) or 0) <= n * 0.2}
                    for eid, ref in sorted(bad_ids.items())]
        top_k = select_top_k(scored, ratio=args.top_ratio)
        k = len(top_k)
        configs_out[name] = {
            "weights": weights, "centrality_mode": c_mode, "code_validation": val,
            "k_at_top_ratio": k,
            "audit_invalid_ranks": hit_rows,
            "audit_invalid_in_topk": sum(1 for r in hit_rows if r["rank"] and r["rank"] <= k),
            "audit_invalid_total": len(hit_rows),
            "audit_invalid_max_rank": max((r["rank"] or 0) for r in hit_rows),
            "audit_invalid_min_rank": min((r["rank"] or n) for r in hit_rows),
            "audit_invalid_min_budget_pct": round(
                100 * max((r["rank"] or 0) for r in hit_rows) / n, 1),
            "tie_block_at_cut": tie_block_at(scored, k),
            "score_distinct_values": len(set(c["score"] for c in scored)),
            "hours_by_strategy": strategy_hours(n, k, args.top_ratio, args.mid_ratio),
            "missed_estimate": {f"top{r:.0%}": missed_estimate(
                n, r, cmeie_recall_at(r, name)) for r in (args.top_ratio, args.mid_ratio)},
            "top_k_head_preview": [
                {"edge_id": c["id"], "head": c["head"][:24], "pred": c["pred"][:16],
                 "score": c["score"], "conflict": c["conflict"], "code_check": c.get("code_check")}
                for c in top_k[:8]],
        }
        b = configs_out[name]["hours_by_strategy"]
        print(f"\n  {name}")
        print(f"    6 条 invalid 边名次：{[r['rank'] for r in hit_rows]} "
              f"→ Top-{args.top_ratio:.0%}（k={k}）内命中 "
              f"{configs_out[name]['audit_invalid_in_topk']}/{len(hit_rows)}"
              f"（最靠后一条第 {configs_out[name]['audit_invalid_max_rank']} 名，"
              f"即全命中所需最小预算 Top-"
              f"{configs_out[name]['audit_invalid_min_budget_pct']}%；"
              f"切点并列块 {configs_out[name]['tie_block_at_cut']['block_size']} 条）")
        print(f"    A 全量 {b['A_全量逐条']['hours']}h（{b['A_全量逐条']['workdays']} 人日）"
              f" | B 仅TopK {b['B_仅审TopK']['hours']}h，省 "
              f"{b['B_仅审TopK']['time_saved_pct']}%，漏检 {len(edges) - k} 条未经检验"
              f" | C 分层 {b['C_分层处置']['hours']}h，省 "
              f"{b['C_分层处置']['time_saved_pct']}%")
        m = configs_out[name]["missed_estimate"].get(f"top{args.top_ratio:.0%}", {})
        if m.get("错误率5%"):
            print(f"    预计漏检（错误率5% 先验，召回锚 {m['recall_at_this_budget']}）："
                  f"{m['错误率5%']['missed']} 条")

    default_name = CONFIGS[0][0]
    d = configs_out[default_name]["hours_by_strategy"]
    nd = configs_out[default_name]["score_distinct_values"]
    report = {
        "purpose": "把 ALOR 排序换算成审核工时，并成对给出节省与漏检风险（业务价值口径）",
        "db": rel(db_path),
        "n_edges": n,
        "status_mix": status_mix,
        "cost_assumptions": {
            "minutes_per_manual_review": T_MANUAL_MIN,
            "minutes_per_batch_rule": T_BATCH_MIN,
            "minutes_per_spot_check": T_SPOT_MIN,
            "spot_check_rate": SPOT_CHECK_RATE,
            "workday_hours": WORKDAY_HOURS,
            "disclaimer": "主观前提（需人工复核），不是从仓库数据推出的；"
                          "改这四个数即可换算到本团队的实际口径",
        },
        "prior_error_rates": list(PRIOR_ERROR_RATES),
        "external_anchors": {
            "standards_audit": rel(AUDIT),
            "cmeie_report": rel(CMEIE),
            "cmeie_top_recall_default_cfg": {f"top{r:.0%}": cmeie_recall_at(r, default_name)
                                             for r in (args.top_ratio, args.mid_ratio)},
        },
        "configs": configs_out,
        "reading_guide": (
            f"可辩护的一句话（用现行默认）：{n} 条边全量逐条审约 "
            f"{d['A_全量逐条']['hours']} 小时（{d['A_全量逐条']['workdays']} 人日）；"
            f"按 ALOR 队列分层处置只需约 {d['C_分层处置']['hours']} 小时，省 "
            f"{d['C_分层处置']['time_saved_pct']}%，且审计已发现的 6 条问题编码全部落在 "
            "Top-"
            f"{configs_out[default_name]['audit_invalid_min_budget_pct']}% "
            "以内、审核人员第一眼就能看到。"
            "两条必须同时说出的限制：(1) 6/6 命中与值校验同源，属同义反复，只证明链路接上；"
            f"关掉值校验后这 6 条散落到第 "
            f"{configs_out[CONFIGS[1][0]]['audit_invalid_min_rank']}–"
            f"{configs_out[CONFIGS[1][0]]['audit_invalid_max_rank']} 名（Top-10% 内 0 命中），"
            "说明它们完全依赖那一个信号；"
            "(2) 在真实抽取错误上 Top-10% 只覆盖约 10.6%、Top-30% 约 31%，"
            "所以 ALOR 是**审核队列的排序器**，不是“可以只看 10%”的过滤器——"
            "策略 C 的批量层与抽检层正是为这个缺口准备的。"),
        "caveats": [
            "自评分模式：候选即图库自身，U 维支撑度信号对每条边一致地 +1，不影响相对排序",
            f"分数并列严重（{nd} 档不同分值覆盖 {n} 条边），Top-K 切点位置有并列块不确定性",
            "漏检估计依赖外部先验错误率，仓库内没有可测的总体错误率分母，故只给敏感性区间",
            "值校验只判'编码是否存在'，不判'编码是否挂对了地方'，后者落在未量化的语义层",
        ],
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n报告已写入: {OUT}")


if __name__ == "__main__":
    main()
