"""图文资产抽取：docx 内嵌图片 / PDF 页面图像 → OCR → modality=image|mixed 统一资产。

背景：`med_asset.py` 只消费 docx 的段落与表格，内嵌图片所在段落文本为空被静默跳过。
本模块补上“图文”这一路，产出与 `med_asset._asset` 同构的资产单元，使图片中的文字
可以进入检索/本体链路，而不是被丢弃。

依赖（全部可选，缺失时降级而不报错）：
  rapidocr-onnxruntime   OCR 引擎（PaddleOCR PP-OCR 模型的 ONNX 推理版，ARM Mac 免编译）
  pypdf                  PDF 页面图像抽取
  pillow / numpy         图像解码与张量转换

设计约定：
  - docx：每张内嵌图片 = 1 个资产，modality="image"，provenance.page=None（docx 无页概念，
    改填 image_index 与近似段落序号）。
  - pdf ：每个“含图页面” = 1 个资产。页面本身有可抽取文字时 modality="mixed"（图文混排页），
    纯图片页 modality="image"；provenance.page 为该页页码（1-based）。
  - OCR 文本写入 content.text（mixed 时为「原生文字 + OCR 文字」），同时保留
    content.ocr_text / content.native_text 便于区分来源；置信度取 OCR 各文本框得分均值。
  - 即使 OCR 无结果也保留资产（text 为空串 + ocr.note 说明），不静默丢图。

用法：
  python mcp_server/image_asset.py --input <docx|pdf> --output <json>
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import re
import sys
import zipfile
from pathlib import Path
from typing import Any

from med_asset import ONTOLOGY_VERSION, _entities, _relations, _sha256, _title

# pypdf 在缺 fontTools 时会逐字体打印 warning，对 OCR 结果无影响，这里降噪
logging.getLogger("pypdf").setLevel(logging.ERROR)

ENGINE_NAME = "rapidocr-onnxruntime"
# 过滤装饰性小图（图标/logo/分隔线）：短边与面积双阈值
MIN_SIDE = 64
MIN_AREA = 120 * 120
DOCX_RASTER = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".gif"}
MAX_LINES = 200

_ENGINE = None
_ENGINE_ERROR: str | None = None


def _mm_doc_id(path: Path) -> str:
    """图文文档 ID：用 MM- 前缀与临床路径文本资产（CP-）区分，避免同名文档撞号。"""
    title = _title(path)
    return "MM-" + hashlib.sha1(title.encode("utf-8")).hexdigest()[:8].upper()


# ---------- OCR ----------
def _get_engine():
    """懒加载单例；导入/初始化失败时记录原因并返回 None（调用方降级）。"""
    global _ENGINE, _ENGINE_ERROR
    if _ENGINE is None and _ENGINE_ERROR is None:
        try:
            from rapidocr_onnxruntime import RapidOCR

            _ENGINE = RapidOCR()
        except Exception as e:  # noqa: BLE001 - 缺依赖/模型损坏都走降级路径
            _ENGINE_ERROR = f"{type(e).__name__}: {e}"
    return _ENGINE


def ocr_available() -> bool:
    return _get_engine() is not None


def to_rgb_array(img):
    """PIL 图 → OCR 输入用的 RGB ndarray，**透明像素先合成白底**。

    为什么必须特殊处理：`Image.convert("RGB")` 直接丢掉 alpha 而不做混合，透明区域
    变成纯黑。中文药品说明书的整页栅格件常见"透明背景 + 深色文字"，喂进去就是黑底
    黑字 → 整页 0 个文本框（2026-12-09 `verify_image_pipeline_zh.py` 在 p208 实测复现，
    当时只在内存里合成白底绕过，未改主链路）。白底是文档扫描件的事实背景，
    不是审美选择：绝大多数图文资产的背景是白的。
    """
    import numpy as np
    from PIL import Image

    if img.mode == "P":
        # 调色板图只有带 transparency 信息时才可能有透明像素
        img = img.convert("RGBA") if "transparency" in img.info else img.convert("RGB")
    if img.mode in ("RGBA", "LA"):
        base = Image.new("RGB", img.size, (255, 255, 255))
        base.paste(img, mask=img.split()[-1])   # 用 alpha 通道作遮罩
        return np.asarray(base)
    return np.asarray(img.convert("RGB"))


def ocr_image(image_bytes: bytes) -> dict[str, Any]:
    """单张图片 OCR → {engine, text, mean_conf, n_boxes, lines} 或带 error 的降级结果。"""
    engine = _get_engine()
    if engine is None:
        return {"engine": ENGINE_NAME, "text": "", "mean_conf": 0.0, "n_boxes": 0,
                "lines": [], "error": _ENGINE_ERROR}
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(image_bytes))
        result, _ = engine(to_rgb_array(img))
    except Exception as e:  # noqa: BLE001
        return {"engine": ENGINE_NAME, "text": "", "mean_conf": 0.0, "n_boxes": 0,
                "lines": [], "error": f"{type(e).__name__}: {e}"}

    lines = []
    for item in result or []:
        # rapidocr 返回 [box, text, score]
        if len(item) < 3:
            continue
        txt = str(item[1]).strip()
        if not txt:
            continue
        lines.append({"text": txt, "conf": round(float(item[2]), 3)})
    text = "\n".join(x["text"] for x in lines)
    confs = [x["conf"] for x in lines]
    return {
        "engine": ENGINE_NAME,
        "text": text,
        "mean_conf": round(sum(confs) / len(confs), 3) if confs else 0.0,
        "n_boxes": len(lines),
        "lines": lines[:MAX_LINES],
        "error": None,
    }


# ---------- 抽取 ----------
def _too_small(width: int | None, height: int | None) -> bool:
    if not width or not height:
        return False
    return min(width, height) < MIN_SIDE or width * height < MIN_AREA


def _docx_image_refs(path: Path) -> list[tuple[str, int]]:
    """document.xml 中图片引用顺序 → [(media 相对路径, 近似段落序号)]。"""
    with zipfile.ZipFile(path) as z:
        rels = z.read("word/_rels/document.xml.rels").decode("utf-8", "ignore")
        rid2target = dict(re.findall(
            r'Id="(rId\d+)"[^>]*?Target="(?:\.\./)?([^"]+\.(?:png|jpe?g|bmp|tiff?|gif|emf|wmf))"',
            rels, re.I))
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    refs: list[tuple[str, int]] = []
    for m in re.finditer(r'r:embed="(rId\d+)"', xml):
        target = rid2target.get(m.group(1))
        if not target:
            continue
        para_idx = xml.count("<w:p ", 0, m.start())  # 近似：引用点之前已开始的段落数
        name = target if target.startswith("word/") else f"word/{target}"
        refs.append((name, para_idx))
    return refs


def extract_docx_images(path: Path) -> list[dict[str, Any]]:
    """抽取 docx 内嵌位图 → [{index, name, bytes, width, height, paragraph}]。"""
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        ordered: list[tuple[str, int | None]] = []
        seen: set[str] = set()
        try:
            for name, para in _docx_image_refs(path):
                if name in names and name not in seen:
                    ordered.append((name, para))
                    seen.add(name)
        except KeyError:  # 无 rels 的异常文档：退化为按文件名顺序
            pass
        for name in sorted(names):  # 未被正文引用的媒体（页眉/页脚等）追加在后
            if name.startswith("word/media/") and name not in seen and not name.endswith("/"):
                ordered.append((name, None))

        out: list[dict[str, Any]] = []
        if not ordered:  # 无内嵌媒体：提前返回，避免在无图像依赖的环境里导入 PIL
            return []

        from PIL import Image

        for name, para in ordered:
            if Path(name).suffix.lower() not in DOCX_RASTER:
                out.append({"name": name, "bytes": b"",
                            "skipped": "非位图格式（EMF/WMF 等矢量图无法 OCR）"})
                continue
            data = z.read(name)
            try:
                with Image.open(io.BytesIO(data)) as im:
                    width, height = im.size
            except Exception as e:  # noqa: BLE001
                out.append({"name": name, "bytes": b"", "skipped": f"图像解码失败: {e}"})
                continue
            if _too_small(width, height):
                out.append({"name": name, "bytes": b"", "width": width, "height": height,
                            "skipped": f"尺寸过小（{width}x{height}）判为装饰图"})
                continue
            out.append({"name": name, "bytes": data, "width": width, "height": height,
                        "paragraph": para})
    return out


def extract_pdf_page_images(path: Path) -> list[dict[str, Any]]:
    """抽取 PDF 每页位图 → [{page, index_in_page, name, bytes, width, height, native_text}]。"""
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    out: list[dict[str, Any]] = []
    seen: set[str] = set()  # 同一图片被 /SMask 等重复引用时只取一次，避免 OCR 文本重复
    for pno, page in enumerate(reader.pages, start=1):
        native = (page.extract_text() or "").strip()
        try:
            images = list(page.images)
        except Exception as e:  # noqa: BLE001
            out.append({"page": pno, "index_in_page": 0, "name": "-", "bytes": b"",
                        "native_text": native, "skipped": f"页面图像解析失败: {e}"})
            continue
        for k, im in enumerate(images, start=1):
            data = im.data
            width = height = None
            try:
                width, height = im.image.size
            except Exception:  # noqa: BLE001
                pass
            if _too_small(width, height):
                continue
            h = hashlib.sha256(data).hexdigest()
            if h in seen:
                continue
            seen.add(h)
            out.append({"page": pno, "index_in_page": k, "name": im.name,
                        "bytes": data, "width": width, "height": height,
                        "native_text": native})
    return out


# ---------- 资产组装 ----------
def _base_asset(path: Path, asset_id: str, modality: str, asset_type: str,
                section: str, locator: str, text: str, disease: str,
                page: int | None, image_index: int | None, img_hash: str,
                confidence: float) -> dict[str, Any]:
    entities = _entities(text, disease)
    std_refs = list(dict.fromkeys(e["std_id"] for e in entities if e["std_id"]))
    return {
        "asset_id": asset_id,
        "modality": modality,
        "asset_type": asset_type,
        "source": {
            "doc_id": _mm_doc_id(path),
            "title": _title(path),
            "version": "n/a",
            "section": section,
            "locator": locator,
            "effective_date": None,
        },
        "content": {"text": text},
        "entities": entities,
        "relations": _relations(entities, disease),
        "provenance": {
            "quote": text[:300],
            "page": page,
            "image_index": image_index,
            "standard_ref": std_refs,
            "source_hash": img_hash,
        },
        "ontology_version": ONTOLOGY_VERSION,
        "confidence": confidence,
    }


def _img_hash(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()[:16]


def docx_image_assets(path: str | Path) -> list[dict[str, Any]]:
    """docx → 图片资产（每张内嵌位图一个）。无图片时返回 []，可无缝接入既有解析链路。"""
    path = Path(path)
    disease = _title(path)
    assets: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, entry in enumerate(extract_docx_images(path), start=1):
        if entry.get("skipped"):
            continue  # 跳过的媒体不成为资产，由 detect_images/verify 汇总报告
        h = _img_hash(entry["bytes"])
        if h in seen:  # 页眉 logo 等重复图
            continue
        seen.add(h)
        ocr = ocr_image(entry["bytes"])
        text = ocr["text"].strip()
        locator = f"内嵌图片#{idx}（{entry['name']}"
        if entry.get("paragraph") is not None:
            locator += f"，约第{entry['paragraph']}段落"
        locator += f"，{entry['width']}x{entry['height']}）"
        asset = _base_asset(
            path, f"{_mm_doc_id(path)}-IMG{idx:03d}", "image", "embedded_image",
            "图文（内嵌图片）", locator, text, disease,
            page=None, image_index=idx, img_hash=h,
            confidence=round(ocr["mean_conf"], 2) if text else 0.0,
        )
        asset["content"]["ocr"] = ocr
        asset["content"]["image"] = {"name": entry["name"], "width": entry["width"],
                                     "height": entry["height"]}
        if not text:
            asset["content"]["ocr"]["note"] = "OCR 未识别出文字（可能为纯图形/低分辨率）"
        assets.append(asset)
    return assets


def pdf_image_assets(path: str | Path) -> list[dict[str, Any]]:
    """pdf → 页面级图片资产（含图页面一个资产；原生文字与 OCR 并存时 modality=mixed）。"""
    path = Path(path)
    disease = _title(path)
    entries = extract_pdf_page_images(path)
    pages: dict[int, list[dict[str, Any]]] = {}
    for e in entries:
        if e.get("skipped") and not e.get("bytes"):
            continue
        pages.setdefault(e["page"], []).append(e)

    assets: list[dict[str, Any]] = []
    for i, (page, imgs) in enumerate(sorted(pages.items()), start=1):
        native = (imgs[0].get("native_text") or "").strip()
        ocr_texts, confs, ocr_lines, errors = [], [], [], []
        for im in imgs:
            ocr = ocr_image(im["bytes"])
            if ocr["text"].strip():
                ocr_texts.append(ocr["text"].strip())
                confs.append(ocr["mean_conf"])
                ocr_lines.extend(ocr["lines"])
            if ocr.get("error"):
                errors.append(ocr["error"])
        ocr_text = "\n".join(ocr_texts)
        text = (native + "\n" + ocr_text).strip() if native else ocr_text
        modality = "mixed" if (native and ocr_text) else "image"

        if native and ocr_text:
            conf = round(0.5 * 0.95 + 0.5 * (sum(confs) / len(confs)), 2)
        elif ocr_text:
            conf = round(sum(confs) / len(confs), 2)
        else:
            conf = 0.90 if native else 0.0

        locator = f"第{page}页 图{len(imgs)}张（{', '.join(im['name'] for im in imgs)}）"
        asset = _base_asset(
            path, f"{_mm_doc_id(path)}-P{page:03d}", modality, "pdf_page_image",
            "图文（PDF 页面图像）", locator, text, disease,
            page=page, image_index=i, img_hash=_sha256(text),
            confidence=conf,
        )
        asset["content"]["native_text"] = native
        asset["content"]["ocr_text"] = ocr_text
        asset["content"]["ocr"] = {
            "engine": ENGINE_NAME,
            "mean_conf": round(sum(confs) / len(confs), 3) if confs else 0.0,
            "n_boxes": len(ocr_lines),
            "lines": ocr_lines[:MAX_LINES],
            "error": errors[0] if errors else None,
        }
        if not ocr_text and not native:
            asset["content"]["ocr"]["note"] = "该页图片未识别出文字"
        assets.append(asset)
    return assets


def parse_image_document(file_path: str | Path) -> list[dict[str, Any]]:
    """按后缀分派：.docx → 内嵌图片；.pdf → 页面图像。"""
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"文件不存在: {file_path}")
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return docx_image_assets(path)
    if suffix == ".pdf":
        return pdf_image_assets(path)
    raise ValueError("图文抽取支持 .docx / .pdf；.doc 需先用 LibreOffice 转换")


def detect_images(file_path: str | Path) -> dict[str, Any]:
    """只检测不 OCR：返回可抽取图片数与跳过原因，用于接入前的门禁判断。"""
    path = Path(file_path)
    suffix = path.suffix.lower()
    if suffix == ".docx":
        entries = extract_docx_images(path)
    elif suffix == ".pdf":
        entries = extract_pdf_page_images(path)
    else:
        raise ValueError("仅支持 .docx / .pdf")
    kept = [e for e in entries if not e.get("skipped")]
    return {
        "file": path.name,
        "extractable": len(kept),
        "skipped": [{"name": e.get("name"), "reason": e.get("skipped")}
                    for e in entries if e.get("skipped")],
        "pages_with_images": sorted({e["page"] for e in kept if e.get("page")}),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="图文资产抽取（docx 内嵌图片 / PDF 页面图像 + OCR）")
    ap.add_argument("--input", required=True, help="输入 .docx / .pdf")
    ap.add_argument("--output", required=True, help="输出资产 JSON 路径")
    args = ap.parse_args()
    assets = parse_image_document(args.input)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(assets, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已生成 {len(assets)} 个图文资产 → {out}", file=sys.stderr)
    for a in assets:
        print(f"  {a['asset_id']:>20} {a['modality']:<6} conf={a['confidence']:.2f} "
              f"chars={len(a['content'].get('text',''))}", file=sys.stderr)


if __name__ == "__main__":
    main()
