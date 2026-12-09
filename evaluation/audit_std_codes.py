"""对**已入库的真实图谱**做全量标准码值校验，输出可放进方案附录的证据。

与 eval_active_learning.py 的区别：那边评的是合成注入，这边评的是自己的生产数据——
接入 ICD-9-CM-3 国家临床版 3.0 后，手术编码第一次进入可判定范围，能自查出图内真伪码。

输出：data/standards_audit.json
用法：python3 evaluation/audit_std_codes.py [--only-current]
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))

from std_codebook import get_codebook  # noqa: E402

DEFAULT_DB = ROOT / "data" / "kg" / "knowledge_graph.db"
OUT = ROOT / "data" / "standards_audit.json"


def _refs(triple: tuple) -> list[str]:
    """一条边的编码引用 = std_ref 列表 + tail 自身（"对应标准编码"类边 tail 即编码串）。"""
    head, tail, ref = triple
    refs = list(json.loads(ref or "[]"))
    if ":" in tail and tail not in refs:
        refs.append(tail)
    return refs


def _nested_tally(per_ref: dict, verdict_of: dict) -> dict[str, dict[str, int]]:
    """{体系: {判定: 编码引用数}}，便于在附录里分体系看覆盖与漏判。"""
    out: dict[str, Counter] = {}
    for ref, slot in per_ref.items():
        out.setdefault(slot["system"] or "(无体系)", Counter())[verdict_of[ref]] += 1
    return {k: dict(v) for k, v in out.items()}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--only-current", action="store_true",
                    help="只统计最新版本（v0.4）的边，排除历史版本快照的重复计数")
    args = ap.parse_args()

    bk = get_codebook()
    cov = bk.coverage_summary()
    con = sqlite3.connect(args.db)
    cols = "head, tail, std_ref, ontology_version, asset_id, quote"
    sql = f"select {cols} from triples"
    params: tuple = ()
    if args.only_current:
        latest = con.execute(
            "select ontology_version from triples group by ontology_version "
            "order by count(*) desc limit 1").fetchone()[0]
        sql += " where ontology_version=?"
        params = (latest,)
    else:
        latest = None
    rows = con.execute(sql, params).fetchall()

    per_ref: dict[str, dict] = {}
    for head, tail, ref, ver, asset_id, quote in rows:
        for r in _refs((head, tail, ref)):
            slot = per_ref.setdefault(r, {
                "ref": r, "system": r.split(":", 1)[0] if ":" in r else "",
                "verdicts": Counter(), "edges": 0,
                "sample_head": head, "sample_asset": asset_id,
                "sample_quote": (quote or "")[:160],
            })
            slot["verdicts"][bk.check_ref(r)] += 1
            slot["edges"] += 1

    verdict_of = {r: ("invalid" if s["verdicts"]["invalid"] else
                      "valid" if s["verdicts"]["valid"] else
                      "uncovered" if s["verdicts"]["uncovered"] else "not_a_code")
                  for r, s in per_ref.items()}
    tally = Counter(verdict_of.values())
    invalid = []
    for r, v in sorted(verdict_of.items()):
        if v != "invalid":
            continue
        s = per_ref[r]
        bad_parts = [p.strip().upper() for p in r.split(":", 1)[1].split("/")
                     if bk.check_code(r.split(":", 1)[0], p) == "invalid"]
        invalid.append({
            "ref": r, "invalid_parts": bad_parts, "edges": s["edges"],
            "system": s["system"], "sample_head": s["sample_head"],
            "sample_asset": s["sample_asset"], "sample_quote": s["sample_quote"],
            "note": ("官方码表查无此码（原文照抄，需复核来源版本）"
                     if "/" not in r else "多码并列中的某段不存在"),
        })

    report = {
        "purpose": "对已入库图谱做全量标准码值校验（真实数据自查，非合成注入）",
        "db": args.db,
        "scope": f"仅 {latest} 边" if latest else "全部版本（含历史快照，同一码会被多版本重复计入 edges）",
        "codebook": cov,
        "edges_scanned": len(rows),
        "distinct_refs": len(per_ref),
        "by_verdict": dict(tally),
        "by_system": _nested_tally(per_ref, verdict_of),
        "invalid_refs": invalid,
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"扫描 {len(rows)} 条边，{len(per_ref)} 个编码引用 → 判定 {dict(tally)}")
    for item in invalid:
        print(f"  ✗ {item['ref']:28s} 坏段={item['invalid_parts']} "
              f"边数={item['edges']} 出处={item['sample_asset']}")
        print(f"    原文：{item['sample_quote']}")
    print(f"报告已写入: {OUT}")


if __name__ == "__main__":
    main()
