"""把药品说明书 Markdown 解析为统一资产单元（与临床路径共用 asset Schema）。

用法：python mcp_server/parse_drug_label.py
输出：data/samples/assets_drug_label.json
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).parent.parent
SRC = ROOT / "data/raw/drug_labels/奥沙利铂说明书.md"
OUT = ROOT / "data/samples/assets_drug_label.json"

EXAM_WORDS = ["神经系统检查", "肾功能", "肝功能", "血常规", "心电图", "胸部CT"]
POPULATION_WORDS = ["哺乳期妇女", "铂类过敏", "肾功能受损", "老年患者", "儿童"]
DRUG_WORDS = ["奥沙利铂", "5-氟尿嘧啶", "亚叶酸", "卡培他滨"]


def sha(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def entities(text: str) -> list[dict]:
    out: list[dict] = []

    def add(mention, etype, conf, std_id=None, role=""):
        if not any(e["mention"] == mention for e in out):
            out.append({"mention": mention, "type": etype, "std_id": std_id,
                        "role": role, "conf": conf})

    for w in DRUG_WORDS:
        if w in text:
            std = "ATC:L01XA03" if w == "奥沙利铂" else None
            add(w, "Drug", 0.9, std, "药物")
    for w in POPULATION_WORDS:
        if w in text:
            add(w, "Population", 0.85, None, "人群")
    for w in EXAM_WORDS:
        if w in text:
            add(w, "Exam", 0.8, None, "检查")
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*mg/m²", text):
        add(f"{m.group(1)}mg/m²", "Dosage", 0.9, None, "剂量")
    return out


def main() -> None:
    text = SRC.read_text(encoding="utf-8")
    # 跳过开头的元信息引用块（> 来源/用途/日期），只保留正文
    text = "\n".join(line for line in text.split("\n") if not line.startswith(">"))
    # 按二级标题切分资产单元
    sections = re.split(r"\n## ", text)
    doc_id = "DRUG-OXALI"
    assets = []
    for i, sec in enumerate(sections):
        if not sec.strip():
            continue
        title = sec.split("\n")[0].strip()[:50]
        body = sec.strip()
        if len(body) < 20:
            continue
        ents = entities(body)
        std_refs = list(dict.fromkeys(e["std_id"] for e in ents if e["std_id"]))
        rels: list[dict] = []
        if any(e["mention"] == "奥沙利铂" for e in ents):
            rels.append({"head": "奥沙利铂", "pred": "药物类别", "tail": "ATC:L01XA03", "evidence_based": True})
        for p in ents:
            if p["type"] == "Population":
                rels.append({"head": "奥沙利铂", "pred": "禁忌人群", "tail": p["mention"], "evidence_based": True})
        assets.append({
            "asset_id": f"{doc_id}-S{i:03d}",
            "modality": "text",
            "asset_type": "drug_label",
            "source": {
                "doc_id": doc_id, "title": "注射用奥沙利铂说明书",
                "version": "2022", "section": title,
                "locator": f"章节{title}", "effective_date": "2022-01-21",
                "source_url": "https://www.dayi.org.cn/drug/1025162",
            },
            "content": {"text": body[:2000]},
            "entities": ents,
            "relations": rels,
            "provenance": {
                "quote": body[:300], "page": None,
                "standard_ref": std_refs, "source_hash": sha(body),
            },
            "ontology_version": "v0.2",
            "confidence": round(min(0.99, 0.7 + 0.05 * len(std_refs)), 2),
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
    OUT.write_text(json.dumps(assets, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"说明书解析为 {len(assets)} 个资产单元 → {OUT}")
    print(f"实体总数: {sum(len(a['entities']) for a in assets)}")


if __name__ == "__main__":
    main()
