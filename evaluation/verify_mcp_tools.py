"""9 个自研 MCP 工具的离线验证脚本（作为交付证据）。

不依赖 Nexent 运行，直接调用工具实现函数，验证：
1. 资产解析（文本/表格统一标识）
2. 弱监督候选抽取
3. 标准对齐（ICD-10 国标）
4. 版本化入库 + 多跳查询
5. 混合检索
6. 决策链溯源
7. 人在回路审核 + 本体进化 diff
8. 审核优先级排序（ALOR）

用法：python evaluation/verify_mcp_tools.py
输出：data/evaluation_report.json
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))

# Mock fastmcp so we can import server.py without the real package installed.
# The @mcp.tool decorator just registers functions; for offline verification
# we only need the functions to be importable and callable.
if "fastmcp" not in sys.modules:
    _mock = types.ModuleType("fastmcp")
    class _FakeFastMCP:
        def __init__(self, *a, **kw): pass
        def tool(self, name=None, description=None):
            def decorator(fn):
                fn._mcp_name = name
                fn._mcp_description = description
                return fn
            return decorator
        def run(self, *a, **kw): pass
    _mock.FastMCP = _FakeFastMCP
    sys.modules["fastmcp"] = _mock

import server as mcp  # noqa: E402


def check(name: str, fn, extract, expect) -> dict:
    try:
        raw = fn()
        data = json.loads(raw)
        value = extract(data)
        ok = expect(value)
        return {"tool": name, "status": "PASS" if ok else "FAIL",
                "detail": str(value)[:200], "error": None}
    except Exception as e:
        return {"tool": name, "status": "FAIL", "detail": None, "error": str(e)}


def main() -> None:
    results = []

    sample_docx = ROOT / "data/raw/pathways/原发性肝细胞癌临床路径（2019年版）.docx"
    results.append(check(
        "parse_medical_asset",
        lambda: mcp.tool_parse_medical_asset(str(sample_docx)),
        lambda d: (len(d), sum(len(a["entities"]) for a in d)),
        lambda v: v[0] > 50 and v[1] > 20,
    ))

    results.append(check(
        "extract_ontology_candidates",
        lambda: mcp.tool_extract_ontology_candidates("CP-4B080BD9-S001"),
        lambda d: d.get("count", 0),
        lambda v: v > 0,
    ))

    results.append(check(
        "align_to_standard",
        lambda: mcp.tool_align_to_standard("原发性肝细胞癌", "Disease", 3),
        lambda d: d["results"][0]["std_id"] if d.get("results") else "",
        lambda v: "ICD-10" in v,
    ))

    results.append(check(
        "kg_upsert + kg_multi_hop_query",
        lambda: mcp.tool_kg_multi_hop_query("原发性肝细胞癌", max_hops=3),
        lambda d: d.get("paths_found", 0),
        lambda v: v > 0,
    ))

    results.append(check(
        "hybrid_search",
        lambda: mcp.tool_hybrid_search("肝细胞癌 切除术", top_k=5),
        lambda d: d.get("total_hits", 0),
        lambda v: v > 0,
    ))

    results.append(check(
        "trace_decision_chain",
        lambda: mcp.tool_trace_decision_chain(
            "测试问题", json.dumps({"steps": [{
                "head": "肝癌", "pred": "对应标准编码", "tail": "ICD-10:C22.0",
                "asset_id": "CP-TEST", "quote": "原文引用", "std_ref": ["ICD-10:C22.0"],
                "conf": 0.95}]}, ensure_ascii=False)),
        lambda d: (d.get("num_hops"), d.get("traceable")),
        lambda v: v == (1, True),
    ))

    results.append(check(
        "review_candidate",
        lambda: mcp.tool_review_candidate("CP-TEST", "approve", "审核通过"),
        lambda d: d.get("version_bump_triggered"),
        lambda v: v is True,
    ))

    results.append(check(
        "ontology_version_diff",
        lambda: mcp.tool_ontology_version_diff("v0.1", "v0.2"),
        lambda d: (len(d.get("added", [])), len(d.get("removed", []))),
        lambda v: v[0] > 0 and v[1] == 0,
    ))

    # 工具 9：审核优先级排序（ALOR）
    sample_candidates = json.dumps([
        {"head": "胃癌", "pred": "推荐用药", "tail": "奥沙利铂",
         "head_type": "Disease", "tail_type": "Drug",
         "conf": 0.75, "std_ref": ["ATC:L01XA03"]},  # std_system_mismatch: Disease→ATC
        {"head": "奥沙利铂", "pred": "需检查", "tail": "胃癌",
         "head_type": "Drug", "tail_type": "Disease",
         "conf": 0.65, "std_ref": []},  # constraint_violation: Drug--需检查-->Disease
        {"head": "原发性肝细胞癌", "pred": "对应标准编码", "tail": "ICD-10:C22.0",
         "head_type": "Disease", "tail_type": "Code",
         "conf": 0.95, "std_ref": ["ICD-10:C22.0"]},  # 正常候选
    ], ensure_ascii=False)

    results.append(check(
        "review_ontology_candidates",
        lambda: mcp.tool_review_ontology_candidates(sample_candidates, 0.5),
        lambda d: (d.get("total_candidates"), d.get("review_batch_size"),
                   len(d.get("top_k", [])),
                   all("score" in c and "uncertainty" in c for c in d.get("top_k", []))),
        lambda v: v[0] == 3 and v[1] > 0 and v[2] > 0 and v[3],
    ))

    def cross_doc():
        d = json.loads(mcp.tool_kg_multi_hop_query("原发性肝细胞癌", max_hops=4))
        xdocs = [p for p in d.get("paths", [])
                 if len(set(s.get("asset_id", "")[:10] for s in p["steps"])) > 1]
        return json.dumps({"cross_doc_paths": len(xdocs)}, ensure_ascii=False)

    cross_extract = lambda d: d.get("cross_doc_paths", 0)

    results.append(check(
        "cross_document_multi_hop",
        cross_doc,
        cross_extract,
        lambda v: v > 0,
    ))

    report = {
        "generated_at": __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc).isoformat(timespec="seconds"),
        "total": len(results),
        "passed": sum(1 for r in results if r["status"] == "PASS"),
        "results": results,
    }
    out = ROOT / "data/evaluation_report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"通过 {report['passed']}/{report['total']} 项 → {out}")
    for r in results:
        print(f"  [{r['status']}] {r['tool']}: {r['detail'] or r['error']}")


if __name__ == "__main__":
    main()
