"""MedAsset MCP Server — 医疗存量数据资产认知自研工具集（9 个工具）。

运行：python mcp_server/server.py          # SSE 传输，端口 8000，端点 /sse
Nexent 注册：服务名 med_asset_mcp，URL http://host.docker.internal:8000/sse

设计要点：
- 每个工具返回带证据的 JSON（asset_id + 原文引用 + 标准编码 + 置信度）
- 工具实现与协议层分离，可离线独立验证（见 evaluation/）
- LLM 调用可插拔：通过环境暴露的 OpenAI 兼容接口，无 Key 时降级为纯规则弱监督
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

from fastmcp import FastMCP

from med_asset import parse_medical_asset
from ontology import (
    DEFAULT_DB, SEED_ONTOLOGY, get_stats, init_db, multi_hop_query,
    upsert_triples, version_diff,
)
from active_learning_review import score_candidates, select_top_k, review_report
from text_match import compact, token_matches

mcp = FastMCP("MedAsset MCP Server")

ROOT = Path(__file__).resolve().parent.parent
# 标准数据：优先项目内 data/standards/，其次环境变量指定，最后常见数据目录
ICD_XLSX = Path(os.getenv(
    "ICD_STANDARD_XLSX",
    str(ROOT / "data/standards/ICD-10-国家临床版2.0.xlsx"),
))
ASSET_DIR = ROOT / "data" / "samples"


# ---------- 工具 1：资产解析与标识（复用已有实现） ----------
@mcp.tool(name="parse_medical_asset", description="解析临床路径/指南文档为统一资产 JSON（文本/表格/图文，带 asset_id 与 provenance）")
def tool_parse_medical_asset(file_uri: str, asset_type: str = "auto") -> str:
    return parse_medical_asset(file_uri, asset_type)


# ---------- 工具 2：弱监督候选抽取 ----------
@mcp.tool(name="extract_ontology_candidates", description="从资产中弱监督抽取候选实体/关系，返回证据句与置信度（无需标注）")
def tool_extract_ontology_candidates(asset_id: str, ontology_version: str = "v0.1") -> str:
    assets: list[dict[str, Any]] = []
    for p in ASSET_DIR.glob("*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, list):
                assets.extend(a for a in data if a.get("asset_id") == asset_id)
        except Exception:
            continue
    if not assets:
        return json.dumps({"error": f"未找到资产 {asset_id}", "hint": "先用 parse_medical_asset 生成资产样例"}, ensure_ascii=False)
    out = []
    for a in assets:
        for e in a.get("entities", []):
            out.append({
                "head": e["mention"], "pred": "是实体", "tail": e["type"],
                "asset_id": asset_id, "quote": a["provenance"]["quote"][:200],
                "std_ref": [e["std_id"]] if e.get("std_id") else [],
                "conf": e.get("conf", 0.7), "status": "candidate",
            })
        for r in a.get("relations", []):
            out.append({
                "head": r["head"], "pred": r["pred"], "tail": r["tail"],
                "asset_id": asset_id, "quote": a["provenance"]["quote"][:200],
                "std_ref": a["provenance"].get("standard_ref", []),
                "conf": 0.8, "status": "candidate",
            })
    return json.dumps({"asset_id": asset_id, "ontology_version": ontology_version,
                       "candidates": out, "count": len(out)}, ensure_ascii=False, indent=2)


# ---------- 工具 3：标准对齐 ----------
@mcp.tool(name="align_to_standard", description="把医学实体对齐到 ICD-10/ICD-9-CM-3/ATC 标准编码，返回 std_id 与相似度")
def tool_align_to_standard(mention: str, entity_type: str = "Disease", top_k: int = 3) -> str:
    std_system = {"Disease": "ICD-10", "Operation": "ICD-9-CM-3", "Drug": "ATC"}.get(entity_type, "ICD-10")
    results: list[dict[str, Any]] = []
    # 路径A：资产中已带标准编码的精确命中
    for p in ASSET_DIR.glob("*.json"):
        try:
            for a in json.loads(p.read_text(encoding="utf-8")):
                for e in a.get("entities", []):
                    sid = e.get("std_id") or ""
                    if sid and (mention in e.get("mention", "") or e.get("mention", "") in mention):
                        results.append({"std_id": sid, "system": sid.split(":")[0],
                                        "similarity": 1.0 if mention == e["mention"] else 0.9,
                                        "source": "asset_exact", "mention": e["mention"]})
        except Exception:
            continue
    # 路径B：国标表模糊匹配（中文名称包含）
    if ICD_XLSX.exists() and entity_type == "Disease" and not results:
        try:
            import openpyxl
            wb = openpyxl.load_workbook(ICD_XLSX, read_only=True)
            ws = wb.active
            for row in ws.iter_rows(min_row=2, max_row=20000, values_only=True):
                code, name = row[0], row[1]
                if name and mention in str(name):
                    results.append({"std_id": f"ICD-10:{code}", "system": "ICD-10",
                                    "similarity": round(0.6 + 0.3 * len(mention) / max(len(str(name)), 1), 2),
                                    "source": "gb_table", "mention": str(name)})
                    if len(results) >= top_k:
                        break
        except Exception as ex:
            results.append({"error": f"国标表读取失败: {ex}"})
    seen, dedup = set(), []
    for r in results:
        if r.get("std_id") in seen:
            continue
        seen.add(r.get("std_id"))
        dedup.append(r)
    dedup.sort(key=lambda x: x.get("similarity", 0), reverse=True)
    return json.dumps({"mention": mention, "entity_type": entity_type,
                       "expected_system": std_system, "results": dedup[:top_k]}, ensure_ascii=False, indent=2)


# ---------- 工具 4：版本化入库 ----------
@mcp.tool(name="kg_upsert", description="把候选三元组版本化写入知识图谱，返回写入结果与 diff")
def tool_kg_upsert(triples_json: str, ontology_version: str = "v0.1", reviewer: str = "auto") -> str:
    triples = json.loads(triples_json) if isinstance(triples_json, str) else triples_json
    return json.dumps(upsert_triples(triples, ontology_version, reviewer), ensure_ascii=False, indent=2)


# ---------- 工具 5：多跳图查询 ----------
@mcp.tool(name="kg_multi_hop_query", description="从实体出发做图多跳检索，返回每跳路径与 provenance（决策溯源）")
def tool_kg_multi_hop_query(start_entity: str, max_hops: int = 3, relation_filter: str | None = None) -> str:
    return json.dumps(multi_hop_query(start_entity, max_hops, relation_filter), ensure_ascii=False, indent=2)


# ---------- 工具 6：混合检索 ----------
@mcp.tool(name="hybrid_search", description="在本地资产库中按关键词/实体/标准编码混合检索证据片段，返回带 asset_id 的片段")
def tool_hybrid_search(query: str, top_k: int = 5, filters: str | None = None) -> str:
    tokens = [t for t in re.split(r"[\s,，、;；]+", query) if t]
    hits: list[dict[str, Any]] = []
    # v0.4 覆盖：顶层样例 + pathways/ 子目录（55 份临床路径批量资产）。
    # 仅本工具读取 pathways；build_graph.py 独立管理图谱导入，不受影响、无重复导入。
    asset_files = sorted(ASSET_DIR.glob("*.json"))
    pathway_dir = ASSET_DIR / "pathways"
    if pathway_dir.is_dir():
        asset_files += sorted(p for p in pathway_dir.glob("*.json") if p.name != "_manifest.json")
    for p in asset_files:
        try:
            for a in json.loads(p.read_text(encoding="utf-8")):
                text = a.get("content", {}).get("text", "")
                folded = compact(text)   # 折行救回用，见 text_match.py
                score = sum(1 for t in tokens if token_matches(t, text, folded))
                std_refs = a.get("provenance", {}).get("standard_ref", [])
                score += 0.5 * sum(1 for t in tokens if any(t in s for s in std_refs))
                if score > 0:
                    hits.append({"asset_id": a["asset_id"], "score": round(score, 2),
                                 "text": text[:300], "standard_ref": std_refs,
                                 "source": a.get("source", {}), "modality": a.get("modality")})
        except Exception:
            continue
    hits.sort(key=lambda x: x["score"], reverse=True)
    return json.dumps({"query": query, "top_k": top_k, "hits": hits[:top_k],
                       "total_hits": len(hits)}, ensure_ascii=False, indent=2)


# ---------- 工具 7：决策链溯源 ----------
@mcp.tool(name="trace_decision_chain", description="把多跳推理轨迹组装为可溯源决策链 JSON（每跳绑定 asset_id/原文/标准编码）")
def tool_trace_decision_chain(question: str, reasoning_trace_json: str) -> str:
    trace = json.loads(reasoning_trace_json) if isinstance(reasoning_trace_json, str) else reasoning_trace_json
    steps = trace.get("steps", []) if isinstance(trace, dict) else trace
    chain = []
    for i, s in enumerate(steps, 1):
        chain.append({
            "step": i,
            "entity": s.get("entity") or s.get("head"),
            "relation": s.get("relation") or s.get("pred"),
            "target": s.get("target") or s.get("tail"),
            "evidence_ref": s.get("evidence_ref") or ([s["asset_id"]] if s.get("asset_id") else []),
            "std_ref": s.get("std_ref", []),
            "quote": s.get("quote", ""),
            "conf": s.get("conf", 0.8),
        })
    confs = [s["conf"] for s in chain if isinstance(s["conf"], (int, float))]
    return json.dumps({"question": question, "chain": chain, "num_hops": len(chain),
                       "overall_conf": round(sum(confs) / len(confs), 2) if confs else 0.0,
                       "traceable": all(s["evidence_ref"] for s in chain)}, ensure_ascii=False, indent=2)


# ---------- 工具 8：人在回路审核 ----------
@mcp.tool(name="review_candidate", description="审核候选三元组：通过则回写为金标注并触发本体新版本，拒绝则标记")
def tool_review_candidate(candidate_id: str, decision: str, note: str = "") -> str:
    init_db(DEFAULT_DB)
    with sqlite3.connect(DEFAULT_DB) as conn:
        if decision.lower() in ("approve", "pass", "通过"):
            conn.execute("UPDATE triples SET status='gold', reviewer=? WHERE id=? OR asset_id=?",
                         ("human", int(candidate_id) if candidate_id.isdigit() else -1, candidate_id))
            conn.commit()
            new_version = "v0.2"
            triggered = True
        elif decision.lower() in ("reject", "拒绝"):
            conn.execute("UPDATE triples SET status='rejected', reviewer=? WHERE id=? OR asset_id=?",
                         ("human", int(candidate_id) if candidate_id.isdigit() else -1, candidate_id))
            conn.commit()
            new_version, triggered = "v0.1", False
        else:
            return json.dumps({"error": f"未知决策: {decision}"}, ensure_ascii=False)
    return json.dumps({"candidate_id": candidate_id, "decision": decision, "note": note,
                       "status": "gold" if triggered else "rejected",
                       "new_ontology_version": new_version if triggered else None,
                       "version_bump_triggered": triggered}, ensure_ascii=False, indent=2)


# ---------- 工具 9：审核优先级排序（ALOR） ----------
@mcp.tool(name="review_ontology_candidates", description="对候选三元组按不确定性×中心性×冲突度打分排序，选出最值得人工审核的 Top-K（审核优先级排序，静态规则版本）")
def tool_review_ontology_candidates(candidates_json: str, review_ratio: float = 0.2, ontology_version: str = "v0.1") -> str:
    candidates = json.loads(candidates_json) if isinstance(candidates_json, str) else candidates_json
    if not isinstance(candidates, list):
        return json.dumps({"error": "candidates_json 必须是 JSON 数组"}, ensure_ascii=False)
    if not candidates:
        return json.dumps({"error": "候选列表为空，请先用 extract_ontology_candidates 抽取候选"}, ensure_ascii=False)
    # 校验必要字段
    required = {"head", "pred", "tail"}
    for i, c in enumerate(candidates):
        missing = required - set(c.keys())
        if missing:
            return json.dumps({"error": f"第 {i} 个候选缺少必要字段: {missing}"}, ensure_ascii=False)
    scored = score_candidates(candidates, db_path=DEFAULT_DB)
    top_k = select_top_k(scored, ratio=review_ratio)
    report = review_report(scored, top_k)
    report["ontology_version"] = ontology_version
    return json.dumps(report, ensure_ascii=False, indent=2)


# ---------- 辅助工具：本体与图库状态 ----------
@mcp.tool(name="ontology_status", description="查看种子本体、图库统计与版本列表")
def tool_ontology_status() -> str:
    return json.dumps({"seed_ontology": SEED_ONTOLOGY, "graph_stats": get_stats()},
                      ensure_ascii=False, indent=2)


@mcp.tool(name="ontology_version_diff", description="对比两个本体版本的三元组差异（动态进化证据）")
def tool_ontology_version_diff(old_version: str = "v0.1", new_version: str = "v0.2") -> str:
    return json.dumps(version_diff(old_version, new_version), ensure_ascii=False, indent=2)


if __name__ == "__main__":
    port = int(os.getenv("MCP_PORT", "8000"))
    mcp.run(transport="sse", host="0.0.0.0", port=port)
