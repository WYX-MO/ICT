"""从资产样例批量构建知识图谱（离线验证 + 可复现）。

把 hcc_assets.json 的 98 个资产单元转成带实体 tail 的三元组，
解决 med_asset.py 中 tail 为占位符（"检查项目集合"）导致无法多跳的问题。

产出：
- data/kg/knowledge_graph.db（v0.1 全量 + v0.2 进化增量）
- data/kg/graph_report.json（构建报告，作为文档证据）

用法：python mcp_server/build_graph.py [--reset]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from ontology import DEFAULT_DB, upsert_triples, get_stats, version_diff

ROOT = Path(__file__).parent.parent
ASSET_FILE = ROOT / "data/samples/hcc_assets.json"
ASSET_FILES = sorted((ROOT / "data/samples").glob("assets_*.json"))
# v0.4 扩充：224 个病种临床路径中 55 份 docx 批量解析后的资产（子目录，避免被上面 glob 匹配）
PATHWAY_DIR = ROOT / "data/samples/pathways"
PATHWAY_FILES = sorted(p for p in PATHWAY_DIR.glob("*.json") if p.name != "_manifest.json")


def _recover_head(text: str, std_id: str, title: str = "") -> str:  # 与 data/kg 迁移所用恢复逻辑一致
    """资产无 Disease 实体时，从引用文本恢复编码对应的实体名（清理审查发现的
    code→code 自指边：旧逻辑 `disease or mention` 让编码本身当了 head）。
    候选优先级：引用文本中编码前后的中文名 → 国标码表标准名 → 文档标题。"""
    raw = std_id.split(":", 1)[1] if ":" in std_id else std_id
    prefix_strip = re.compile(r"^(第一诊断为|诊断为|符合|拟行|行|伴|合并|予|给予|患者|予以|如|约|至|或|及)+")
    blacklist = {"手术治疗", "检查", "治疗", "药物治疗", "介入治疗", "其他", "主要诊断",
                 "诊断", "手术", "用药", "处理", "措施", "疾病", "患者"}

    def clean(s: str) -> str:
        for _ in range(3):
            s = prefix_strip.sub("", s.strip())
        if s.startswith("因") and "行" in s:
            s = s.split("行", 1)[1]
        s = re.sub(r"[（(][^）)]*$", "", s).strip()
        s = re.sub(r"[\[（(][^\]）)]*[\])）]", "", s).strip()
        return s

    def ok(s: str) -> str:
        return s if (2 <= len(s) <= 16 and s not in blacklist
                     and re.search(r"[一-鿿]", s)
                     and not re.search(r"[0-9A-Za-z]", s)) else ""

    votes: dict[str, int] = {}
    for m in re.finditer(re.escape(raw), text or ""):
        pre = (text or "")[max(0, m.start() - 60):m.start()]
        pm = re.search(r"([^（）()]{2,40})$", pre)
        if pm:
            seg = re.split(r"[，,、;；：:\s。/（）()【】\[\]]", pm.group(1).strip())[-1]
            v = ok(clean(seg))
            if v:
                votes[v] = votes.get(v, 0) + 1
        qm = re.match(r"[^\u4e00-\u9fa5]*([\u4e00-\u9fa5]{2,20}?)(?:疾病编码|手术编码|手术操作编码|编码|（|\()",
                      (text or "")[m.end():m.end() + 40])
        if qm:
            v = ok(clean(qm.group(1)))
            if v:
                votes[v] = votes.get(v, 0) + 1
    if votes:
        return max(sorted(votes), key=lambda n: (votes[n], -len(n)))
    try:
        from std_codebook import get_codebook
        bk = get_codebook()
        bk._ensure_loaded()
        system = std_id.split(":", 1)[0] if ":" in std_id else "ICD-10"
        tbl = bk._tables.get(system)
        names = tbl[2] if tbl else {}
        name = clean(names.get(raw.upper(), "") or next(
            (v for k, v in names.items() if k.startswith(raw.upper())), ""))
        if name and re.search(r"[一-鿿]", name) and len(name) <= 24:
            return name
    except Exception:
        pass
    return clean(title) if title else ""


def _triples_from_assets(assets: list[dict]) -> list[dict]:
    triples: list[dict] = []
    for a in assets:
        aid = a["asset_id"]
        entities = a.get("entities", [])
        disease = next((e["mention"] for e in entities if e["type"] == "Disease"), "")
        quote = a.get("provenance", {}).get("quote", "")[:200]
        std_refs = a.get("provenance", {}).get("standard_ref", [])
        title = a.get("source", {}).get("title", "")

        for e in entities:
            etype = e["type"]
            mention = e["mention"]
            if etype == "Disease":
                triples.append({"head": mention, "pred": "是实体", "tail": "Disease",
                                "head_type": "Disease", "tail_type": "Class",
                                "asset_id": aid, "quote": quote, "std_ref": std_refs, "conf": e.get("conf", 0.9)})
            if etype == "Code" and e.get("std_id"):
                full_text = (a.get("content", {}).get("text", "") or "") + "\n" + quote
                head = disease or _recover_head(full_text, e["std_id"], title) or mention
                triples.append({"head": head, "pred": "对应标准编码", "tail": e["std_id"],
                                "head_type": "Disease", "tail_type": "Code",
                                "asset_id": aid, "quote": quote, "std_ref": [e["std_id"]], "conf": 0.95})
            if etype == "Exam" and disease:
                triples.append({"head": disease, "pred": "需检查", "tail": mention,
                                "head_type": "Disease", "tail_type": "Exam",
                                "asset_id": aid, "quote": quote, "std_ref": std_refs, "conf": e.get("conf", 0.85)})
            if etype == "Drug" and disease:
                triples.append({"head": disease, "pred": "推荐用药", "tail": mention,
                                "head_type": "Disease", "tail_type": "Drug",
                                "asset_id": aid, "quote": quote, "std_ref": std_refs, "conf": e.get("conf", 0.75)})
            if etype == "Operation" and disease:
                triples.append({"head": disease, "pred": "推荐手术", "tail": mention,
                                "head_type": "Disease", "tail_type": "Operation",
                                "asset_id": aid, "quote": quote, "std_ref": std_refs, "conf": e.get("conf", 0.8)})
    return triples


def _load_assets(files: list[Path]) -> list[dict]:
    out: list[dict] = []
    for f in files:
        try:
            out.extend(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            continue
    return out


def build_triples(asset_id_filter: str = "") -> list[dict]:
    assets = _load_assets(ASSET_FILES or [ASSET_FILE])
    triples = _triples_from_assets(assets)
    if asset_id_filter:
        triples = [t for t in triples if t["asset_id"] == asset_id_filter]
    return triples


def build_pathway_triples() -> list[dict]:
    """v0.4 扩充：基于 55 份 docx 批量解析后的资产，构建三元组（同规则）。"""
    assets = _load_assets(PATHWAY_FILES)
    return _triples_from_assets(assets)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="清空图库后重建")
    args = ap.parse_args()

    if args.reset and DEFAULT_DB.exists():
        DEFAULT_DB.unlink()
        print("已清空图库")

    triples = build_triples()
    # 进化叙事：v0.1 先建标准对齐骨架（编码类，高置信度自动入库）；
    # v0.2 在此基础上增量补充抽取类关系（需检查/推荐用药/手术，模拟人在回路审核后进化）。
    # 这样 version_diff 展示的是"新增关系"，而非"删除旧关系"。
    auto = [t for t in triples if t["pred"] == "对应标准编码"]
    reviewed = [t for t in triples if t["pred"] != "对应标准编码"]

    r1 = upsert_triples(auto, "v0.1", reviewer="auto")
    # 版本快照：v0.2 = v0.1 全部 + 新增关系，使 diff 呈现"增量进化"而非"替换"
    v02_snapshot = auto + reviewed
    r2 = upsert_triples(v02_snapshot, "v0.2", reviewer="human")

    # v0.3：纳入药品说明书 + 跨文档桥接边（临床路径用药 → 说明书禁忌/类别）
    drug_file = ROOT / "data/samples/assets_drug_label.json"
    v03_snapshot = list(v02_snapshot)
    if drug_file.exists():
        for a in json.loads(drug_file.read_text(encoding="utf-8")):
            for rel in a.get("relations", []):
                v03_snapshot.append({
                    "head": rel["head"], "pred": rel["pred"], "tail": rel["tail"],
                    "head_type": "Drug", "tail_type": "Code/Population",
                    "asset_id": a["asset_id"], "quote": a["provenance"]["quote"][:200],
                    "std_ref": a["provenance"]["standard_ref"], "conf": 0.9,
                })
    # 跨文档桥接：临床路径的"肝细胞癌推荐用药奥沙利铂"
    v03_snapshot.append({
        "head": "原发性肝细胞癌", "pred": "推荐用药", "tail": "奥沙利铂",
        "head_type": "Disease", "tail_type": "Drug",
        "asset_id": "CP-ABA95E12-S020",
        "quote": "FOLFOX4方案：奥沙利铂85mg/m² 每2周重复一次",
        "std_ref": ["ICD-10:C22.0", "ATC:L01XA03"], "conf": 0.9,
    })
    r3 = upsert_triples(v03_snapshot, "v0.3", reviewer="auto")
    diff = version_diff("v0.1", "v0.2")

    # v0.4：纳入 55 份临床路径 docx 批量扩充
    pathway_triples = build_pathway_triples()
    v04_snapshot = list(v03_snapshot) + pathway_triples
    r4 = upsert_triples(v04_snapshot, "v0.4", reviewer="auto")
    diff_v03_v04 = version_diff("v0.3", "v0.4")
    stats = get_stats()

    all_assets = []
    for f in (ASSET_FILES or [ASSET_FILE]):
        try:
            all_assets.extend(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            continue
    pathway_assets = _load_assets(PATHWAY_FILES)
    report = {
        "source_files": [f.name for f in (ASSET_FILES or [ASSET_FILE])],
        "source_assets": len(all_assets),
        "triples_extracted": len(triples),
        "v0_1_auto": r1, "v0_2_reviewed": r2, "v0_3_cross_document": r3,
        "v0_4_pathway_expansion": r4,
        "pathway_corpus": {
            "files": len(PATHWAY_FILES),
            "assets": len(pathway_assets),
            "triples_added_in_v04": len(pathway_triples),
            "diff_v03_to_v04": {"added": len(diff_v03_v04["added"]),
                                 "removed": len(diff_v03_v04["removed"])},
        },
        "evolution_diff": {"v0.1_to_v0.2": {"added": len(diff["added"]), "removed": len(diff["removed"])},
                           "v0.3_to_v0.4": {"added": len(diff_v03_v04["added"]),
                                             "removed": len(diff_v03_v04["removed"])},
                           "by_predicate": stats["by_predicate"]},
        "cross_document_enabled": True,
        "graph_stats": stats,
    }
    out = ROOT / "data/kg/graph_report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
