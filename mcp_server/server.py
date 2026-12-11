"""MedAsset MCP Server — 医疗存量数据资产认知自研工具集（11 个工具）。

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
    next_version, upsert_triples, version_diff,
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


def _iter_asset_files() -> list[Path]:
    """资产 JSON 文件清单：顶层样例 + pathways/ 子目录（v0.4 批量资产）。

    此前 extract/align 只扫顶层、hybrid 单独补了 pathways/，同一件事两份代码，
    加子目录必漏（审查 D-04）。三处统一走这里。
    """
    files = sorted(ASSET_DIR.glob("*.json"))
    sub = ASSET_DIR / "pathways"
    if sub.is_dir():
        files += sorted(p for p in sub.glob("*.json") if p.name != "_manifest.json")
    return files


def _load_assets() -> list[dict[str, Any]]:
    """全量资产对象列表（容忍单对象文件与顶层数组文件）。"""
    out: list[dict[str, Any]] = []
    for p in _iter_asset_files():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, list):
            out.extend(a for a in data if isinstance(a, dict))
        elif isinstance(data, dict):
            out.append(data)
    return out


_ASSET_IDS: set[str] | None = None


def known_asset_ids() -> set[str]:
    """进程内缓存的已知 asset_id 集合（含 doc 级 id），供溯源存在性校验。"""
    global _ASSET_IDS
    if _ASSET_IDS is None:
        ids: set[str] = set()
        for a in _load_assets():
            aid = a.get("asset_id")
            if aid:
                ids.add(aid)
            doc = (a.get("source") or {}).get("doc_id") or (a.get("provenance") or {}).get("doc_id")
            if doc:
                ids.add(doc)
        _ASSET_IDS = ids
    return _ASSET_IDS


_GB_INDEX: list[tuple[str, str]] | None = None


def _gb_name_index() -> list[tuple[str, str]]:
    """一次性读全表建 (code, name) 索引，进程内复用，避免每次调用重读 3.5 万行。"""
    global _GB_INDEX
    if _GB_INDEX is None:
        import openpyxl
        wb = openpyxl.load_workbook(ICD_XLSX, read_only=True)
        ws = wb.active
        _GB_INDEX = [(str(r[0]).strip(), str(r[1]).strip())
                     for r in ws.iter_rows(min_row=2, values_only=True)
                     if r and r[0] and r[1]]
    return _GB_INDEX


# ---------- 工具 1：资产解析与标识（复用已有实现） ----------
@mcp.tool(name="parse_medical_asset", description="解析临床路径/指南文档为统一资产 JSON（文本/表格/图文，带 asset_id 与 provenance）")
def tool_parse_medical_asset(file_uri: str, asset_type: str = "auto") -> str:
    return parse_medical_asset(file_uri, asset_type)


# ---------- 工具 2：弱监督候选抽取 ----------
@mcp.tool(name="extract_ontology_candidates", description="从资产中弱监督抽取候选实体/关系，返回证据句与置信度（无需标注）")
def tool_extract_ontology_candidates(asset_id: str, ontology_version: str = "v0.1") -> str:
    assets = [a for a in _load_assets() if a.get("asset_id") == asset_id]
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
    # 路径A：资产中已带标准编码的精确命中（含 pathways/ 子目录，走 _iter_asset_files）
    for a in _load_assets():
        for e in a.get("entities", []):
            sid = e.get("std_id") or ""
            if sid and (mention in e.get("mention", "") or e.get("mention", "") in mention):
                results.append({"std_id": sid, "system": sid.split(":")[0],
                                "similarity": 1.0 if mention == e.get("mention") else 0.9,
                                "source": "asset_exact", "mention": e.get("mention")})
    # 路径B：国标表模糊匹配（中文名称包含）——全表扫描 + 进程内索引缓存。
    # 旧实现 max_row=20000 把 35,862 行截掉近一半（三踝骨折在第 29,923 行永远扫不到），
    # 且无法区分"码表没有"与"没扫到"（审查 D-05）。
    scanned = 0
    if ICD_XLSX.exists() and entity_type == "Disease" and not results:
        try:
            index = _gb_name_index()
            scanned = len(index)
            for code, name in index:
                if mention in name:
                    results.append({"std_id": f"ICD-10:{code}", "system": "ICD-10",
                                    "similarity": round(0.6 + 0.3 * len(mention) / max(len(name), 1), 2),
                                    "source": "gb_table", "mention": name})
                    if len(results) >= top_k:
                        break
        except Exception as ex:
            return json.dumps({"error": f"国标表读取失败: {ex}", "mention": mention}, ensure_ascii=False)
    seen, dedup = set(), []
    for r in results:
        if r.get("std_id") in seen:
            continue
        seen.add(r.get("std_id"))
        dedup.append(r)
    dedup.sort(key=lambda x: x.get("similarity", 0), reverse=True)
    return json.dumps({"mention": mention, "entity_type": entity_type,
                       "expected_system": std_system, "results": dedup[:top_k],
                       "matched": bool(dedup), "scanned_rows": scanned,
                       "codebook": ICD_XLSX.name if ICD_XLSX.exists() else None},
                      ensure_ascii=False, indent=2)


# ---------- 工具 4：版本化入库 ----------
@mcp.tool(name="kg_upsert", description=(
    "把候选三元组版本化写入知识图谱，返回写入结果与 diff。"
    "triples_json 字段契约（键名必须用这些，别名 subject/relation/object/evidence/confidence 会自动归一）："
    '[{"head":"疾病名","pred":"对应标准编码","tail":"S82.801",'
    '"asset_id":"CP-XXXX","quote":"原文句子","conf":0.9,'
    '"std_ref":["S82.801"],"status":"candidate"}]。'
    "pred 只能是种子本体里的关系之一；缺 head/pred/tail 会显式报错；"
    "缺 asset_id 的边会落 unverified 而不是 auto。"
    "ontology_version 留空 = 自动落在最新版+0.1，不再默认污染种子版 v0.1。"))
def tool_kg_upsert(triples_json: str, ontology_version: str | None = None, reviewer: str = "auto") -> str:
    try:
        triples = json.loads(triples_json) if isinstance(triples_json, str) else triples_json
        target = ontology_version or next_version(DEFAULT_DB)
        return json.dumps(upsert_triples(triples, target, reviewer), ensure_ascii=False, indent=2)
    except ValueError as ve:
        return json.dumps({"error": str(ve)}, ensure_ascii=False)


# ---------- 工具 5：多跳图查询 ----------
@mcp.tool(name="kg_multi_hop_query", description="从实体出发做图多跳检索，返回每跳路径与 provenance（决策溯源）")
def tool_kg_multi_hop_query(start_entity: str, max_hops: int = 3, relation_filter: str | None = None) -> str:
    return json.dumps(multi_hop_query(start_entity, max_hops, relation_filter), ensure_ascii=False, indent=2)


# ---------- 工具 6：混合检索 ----------
@mcp.tool(name="hybrid_search", description="在本地资产库中按关键词/实体/标准编码混合检索证据片段，返回带 asset_id 的片段")
def tool_hybrid_search(query: str, top_k: int = 5, filters: str | None = None) -> str:
    tokens = [t for t in re.split(r"[\s,，、;；]+", query) if t]
    hits: list[dict[str, Any]] = []
    # v0.4 覆盖：顶层样例 + pathways/ 子目录（统一走 _iter_asset_files，见 D-04 修复）
    for p in _iter_asset_files():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        for a in (data if isinstance(data, list) else [data]):
            text = a.get("content", {}).get("text", "")
            folded = compact(text)   # 折行救回用，见 text_match.py
            score = sum(1 for t in tokens if token_matches(t, text, folded))
            std_refs = a.get("provenance", {}).get("standard_ref", [])
            score += 0.5 * sum(1 for t in tokens if any(t in s for s in std_refs))
            if score > 0:
                hits.append({"asset_id": a["asset_id"], "score": round(score, 2),
                             "text": text[:300], "standard_ref": std_refs,
                             "source": a.get("source", {}), "modality": a.get("modality")})
    hits.sort(key=lambda x: x["score"], reverse=True)
    return json.dumps({"query": query, "top_k": top_k, "hits": hits[:top_k],
                       "total_hits": len(hits)}, ensure_ascii=False, indent=2)


# ---------- 工具 7：决策链溯源 ----------
@mcp.tool(name="trace_decision_chain", description="把多跳推理轨迹组装为可溯源决策链 JSON（每跳绑定 asset_id/原文/标准编码）")
def tool_trace_decision_chain(question: str, reasoning_trace_json: str) -> str:
    trace = json.loads(reasoning_trace_json) if isinstance(reasoning_trace_json, str) else reasoning_trace_json
    steps = trace.get("steps", []) if isinstance(trace, dict) else trace
    known = known_asset_ids()
    chain = []
    for i, s in enumerate(steps, 1):
        refs = list(s.get("evidence_ref") or ([s["asset_id"]] if s.get("asset_id") else []))
        unknown = [r for r in refs if r not in known]
        chain.append({
            "step": i,
            "entity": s.get("entity") or s.get("head"),
            "relation": s.get("relation") or s.get("pred"),
            "target": s.get("target") or s.get("tail"),
            "evidence_ref": refs,
            "unverified_ref": bool(unknown),   # 引用了资产库里不存在的 id（审查 X-04）
            "std_ref": s.get("std_ref", []),
            "quote": s.get("quote", ""),
            "conf": s.get("conf", 0.8),
        })
    confs = [s["conf"] for s in chain if isinstance(s["conf"], (int, float))]
    return json.dumps({"question": question, "chain": chain, "num_hops": len(chain),
                       "overall_conf": round(sum(confs) / len(confs), 2) if confs else 0.0,
                       # 空链不等于"完全可溯源"（all([]) 恒真，审查 X-03）；
                       # 引用不存在的资产也不算溯源（X-04）
                       "traceable": bool(chain) and all(s["evidence_ref"] for s in chain)
                                    and not any(s["unverified_ref"] for s in chain)},
                      ensure_ascii=False, indent=2)


# ---------- 工具 8：人在回路审核 ----------
@mcp.tool(name="review_candidate", description="审核候选三元组：按三元组行 id 单条回写 status（approve→gold / reject→rejected）与 reviewer=human。只做单条状态回写，不伪造版本升级；本体版本增长由 kg_upsert 的批量入库触发")
def tool_review_candidate(candidate_id: str, decision: str, note: str = "") -> str:
    # 旧实现的 WHERE id=? OR asset_id=? 会把整个资产的边批量改状态（审查 X-01），
    # 且 approve 分支硬编码返回 v0.2 假装触发了版本升级。两者都改掉：
    # 只认数字行 id、只动那一条、如实报告没有版本变化。
    if not candidate_id.isdigit():
        return json.dumps({"error": f"candidate_id 必须是 triples 表行 id（数字），收到 {candidate_id!r}",
                           "hint": "用 kg_upsert/查询返回里的 id 字段，不要传 asset_id"}, ensure_ascii=False)
    decision_l = decision.lower()
    if decision_l in ("approve", "pass", "通过"):
        status = "gold"
    elif decision_l in ("reject", "拒绝"):
        status = "rejected"
    else:
        return json.dumps({"error": f"未知决策: {decision}"}, ensure_ascii=False)
    init_db(DEFAULT_DB)
    with sqlite3.connect(DEFAULT_DB) as conn:
        cur = conn.execute("UPDATE triples SET status=?, reviewer='human' WHERE id=?",
                           (status, int(candidate_id)))
        conn.commit()
        if cur.rowcount != 1:
            return json.dumps({"error": f"id={candidate_id} 不存在，未做任何修改"}, ensure_ascii=False)
    return json.dumps({"candidate_id": int(candidate_id), "decision": decision, "note": note,
                       "status": status, "rows_updated": 1,
                       "new_ontology_version": None, "version_bump_triggered": False},
                      ensure_ascii=False, indent=2)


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


@mcp.tool(name="ontology_version_diff", description="对比两个本体版本的三元组差异（累积语义：版本集合=版本号≤它的全部行之并集；版本不存在会报错而不是假装有变化）")
def tool_ontology_version_diff(old_version: str = "v0.1", new_version: str = "v0.2") -> str:
    try:
        return json.dumps(version_diff(old_version, new_version), ensure_ascii=False, indent=2)
    except ValueError as ve:
        return json.dumps({"error": str(ve)}, ensure_ascii=False)


if __name__ == "__main__":
    port = int(os.getenv("MCP_PORT", "8000"))
    mcp.run(transport="sse", host="0.0.0.0", port=port)
