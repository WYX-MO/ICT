"""医疗存量文档资产解析：把临床路径 Word 切分为带 provenance 的统一资产单元。

既可独立运行生成离线验证证据，也可作为 FastMCP 工具被 Nexent Agent 调用：

    python med_asset.py --input <docx> --output <json>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from docx import Document

ONTOLOGY_VERSION = "v0.1"

# 实体识别词典（低资源场景：不依赖标注数据，先做规则/词典弱监督）
EXAM_WORDS = [
    "超声", "超声造影", "CT", "MRI", "肝动脉造影", "病理", "穿刺", "AFP",
    "血常规", "尿常规", "肝功能", "肾功能", "凝血功能", "心电图", "胸片",
]
OPERATION_WORDS = ["切除术", "移植术", "成形术", "旁路移植术", "手术", "穿刺"]
DRUG_SUFFIX = r"(?:注射液|片|胶囊|颗粒|口服液|分散片|缓释片|软膏)"
ICD10_RE = re.compile(r"ICD-10[：:]\s*([A-Za-z]\d{2}(?:\.\d+)?)")
ICD9_RE = re.compile(r"ICD-9-CM-3[：:]\s*([\d.]+(?:/[\d.]+)*)")
DRUG_RE = re.compile(r"([\u4e00-\u9fa5]{2,10})" + DRUG_SUFFIX)
SECTION_RE = re.compile(r"^[一二三四五六七八九十]+、|^（[一二三四五六七八九十]+）|^\d+[.．、]")


def _sha256(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _doc_id(path: Path) -> str:
    """内容哈希而非文件名哈希（审查 X-02）：同内容改名重传不再重复建资产。

    取 docx 原始字节 sha256——改名不动字节，覆盖审查用例的场景；
    文件名只进 _title() 供展示。若日后要容忍"重新另存"级别的字节漂移，
    再升级为解析后正文的哈希（代价是解析两遍）。
    """
    return "CP-" + hashlib.sha256(path.read_bytes()).hexdigest()[:8].upper()


def _title(path: Path) -> str:
    return path.stem.replace("（2019年版）", "").replace("临床路径", "").strip()


def _entities(text: str, disease: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []

    def add(mention: str, etype: str, conf: float, std_id: str | None = None, role: str = "") -> None:
        if not any(e["mention"] == mention for e in found):
            found.append({
                "mention": mention, "type": etype, "std_id": std_id,
                "role": role, "conf": conf,
            })

    if disease and disease in text:
        m = ICD10_RE.search(text)
        add(disease, "Disease", 0.95, "ICD-10:" + m.group(1) if m else None, "第一诊断")

    for m in ICD10_RE.finditer(text):
        add(m.group(1), "Code", 0.99, "ICD-10:" + m.group(1), "标准编码")
    for m in ICD9_RE.finditer(text):
        add(m.group(1), "Code", 0.99, "ICD-9-CM-3:" + m.group(1), "手术操作编码")
    for word in EXAM_WORDS:
        if word in text:
            add(word, "Exam", 0.85, None, "检查项目")
    for m in DRUG_RE.finditer(text):
        add(m.group(1), "Drug", 0.75, None, "用药")
    for word in OPERATION_WORDS:
        if word in text:
            add(word, "Operation", 0.80, None, "治疗操作")
    return found


def _relations(entities: list[dict[str, Any]], disease: str) -> list[dict[str, Any]]:
    rels: list[dict[str, Any]] = []
    types = {e["type"] for e in entities}
    if disease and "Exam" in types:
        rels.append({"head": disease, "pred": "需检查", "tail": "检查项目集合", "evidence_based": True})
    if disease and ("Drug" in types or "Operation" in types):
        rels.append({"head": disease, "pred": "推荐治疗", "tail": "治疗/用药集合", "evidence_based": True})
    code = next((e["std_id"] for e in entities if e["type"] == "Code" and e["std_id"]), None)
    if code and disease:
        rels.append({"head": disease, "pred": "对应标准编码", "tail": code, "evidence_based": True})
    return rels


def _asset(
    path: Path, idx: int, modality: str, asset_type: str,
    section: str, locator: str, text: str, disease: str,
) -> dict[str, Any]:
    entities = _entities(text, disease)
    std_refs = list(dict.fromkeys(e["std_id"] for e in entities if e["std_id"]))
    conf = round(min(0.99, 0.70 + 0.05 * len(std_refs) + 0.02 * len(entities)), 2)
    return {
        "asset_id": f"{_doc_id(path)}-S{idx:03d}",
        "modality": modality,
        "asset_type": asset_type,
        "source": {
            "doc_id": _doc_id(path),
            "title": _title(path),
            "version": "2019",
            "section": section,
            "locator": locator,
            "effective_date": "2019-12-29",
        },
        "content": {"text": text},
        "entities": entities,
        "relations": _relations(entities, disease),
        "provenance": {
            "quote": text[:300],
            "page": None,
            "standard_ref": std_refs,
            "source_hash": _sha256(text),
        },
        "ontology_version": ONTOLOGY_VERSION,
        "confidence": conf,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def parse_medical_asset(file_path: str, asset_type: str = "auto",
                        include_images: bool = True) -> str:
    """解析临床路径 docx，返回资产 JSON 数组字符串（FastMCP 可直接暴露为 tool）。

    include_images=True 时追加内嵌图片的图文资产（OCR 见 image_asset.py）；
    纯文本文档无内嵌图片，输出与关闭该开关时逐字节一致。
    """
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"文件不存在: {file_path}")
    if path.suffix.lower() != ".docx":
        raise ValueError("当前离线解析仅支持 .docx；.doc 需先用 LibreOffice 转换")

    doc = Document(str(path))
    disease = _title(path)
    assets: list[dict[str, Any]] = []
    section = "文档开头"

    for i, para in enumerate(doc.paragraphs):
        text = para.text.strip()
        if not text:
            continue
        if SECTION_RE.match(text) and len(text) < 60:
            section = text
        assets.append(_asset(path, len(assets) + 1, "text", "guideline_text",
                             section, f"段落{i + 1}", text, disease))

    for ti, table in enumerate(doc.tables):
        header = " | ".join(c.text.strip().replace("\n", " ") for c in table.rows[0].cells)
        for ri, row in enumerate(table.rows[1:], start=2):
            text = " | ".join(c.text.strip().replace("\n", " ") for c in row.cells)
            if not text.strip(" |"):
                continue
            assets.append(_asset(
                path, len(assets) + 1, "table", "pathway_table",
                f"路径表单{ti + 1}", f"表{ti + 1} 行{ri}（表头: {header[:80]}）",
                text, disease,
            ))

    # 图文这一路：无图片文档零新增资产；OCR 依赖缺失时保留资产并标注原因，不静默丢图。
    if include_images:
        try:
            from image_asset import docx_image_assets

            assets.extend(docx_image_assets(path))
        except ImportError as e:  # 未安装 pypdf/Pillow 等图片依赖
            print(f"[med_asset] 跳过图文抽取（缺少依赖: {e}）", file=sys.stderr)
        except Exception as e:  # 图片异常不应影响文本/表格主链路
            print(f"[med_asset] 图文抽取失败: {type(e).__name__}: {e}", file=sys.stderr)

    return json.dumps(assets, ensure_ascii=False, indent=2)


def main() -> None:
    ap = argparse.ArgumentParser(description="临床路径文档 → 统一资产 JSON")
    ap.add_argument("--input", required=True, help="输入 .docx 路径")
    ap.add_argument("--output", required=True, help="输出 JSON 路径")
    args = ap.parse_args()
    data = parse_medical_asset(args.input)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(data, encoding="utf-8")
    assets = json.loads(data)
    print(f"已解析 {len(assets)} 个资产单元 → {out}")
    print(f"实体总数: {sum(len(a['entities']) for a in assets)}")


if __name__ == "__main__":
    main()
