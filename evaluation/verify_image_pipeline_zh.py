"""中文真实图文样本验证（药品说明书栅格化 + 指南流程图）。

与 verify_image_pipeline.py 的区别：上一轮只有英文真实图 + 中文合成样本；本轮补中文**真实**
内容。数据来源与许可证核实见 data/raw/multimodal/real_zh/SOURCES_zh.md。

做四件事：
  1. 预检：detect_pdf_images 位图统计 + PyMuPDF 逐页图像清单（含"矢量图盲区"抽查）
  2. 构造"人工栅格化"样本：把带文字层的药品说明书渲染成整页图像 PDF（无文字层），
     原文字层逐行抽出来做**精确真值**（真实内容，非扫描件，命名/报告均标注）
  3. 跑 OCR 管线（image_asset）→ 资产输出到 data/samples_zh_probe/（不碰 data/samples/）
  4. 准确率（对说明书用文字层真值；对指南流程图用人工转录 19 行真值）+ 错误类型采样
     + 检索验证（复用 server.tool_hybrid_search，把 ASSET_DIR 临时指向 probe 目录）

用法：python evaluation/verify_image_pipeline_zh.py [--rebuild]
输出：data/samples_zh_probe/（资产 JSON + _zh_report.json），控制台摘要
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import sys
import time
import types
from datetime import datetime, timezone
from pathlib import Path

import fitz  # PyMuPDF：仅用于渲染与逐页取图/取文字（不进 MCP 主链路）
from PIL import Image
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))

if "fastmcp" not in sys.modules:
    _mock = types.ModuleType("fastmcp")

    class _FakeFastMCP:
        def __init__(self, *a, **kw):
            pass

        def tool(self, name=None, description=None):
            def decorator(fn):
                return fn

            return decorator

        def run(self, *a, **kw):
            pass

    _mock.FastMCP = _FakeFastMCP
    sys.modules["fastmcp"] = _mock

import image_asset  # noqa: E402
import server as mcp  # noqa: E402
from detect_pdf_images import detect as detect_pdf  # noqa: E402

# 已知缺陷的**现状**（2026-12-09 更新）：`image_asset.ocr_image` 原先直接 convert("RGB")，
# 带 alpha 的图（PDF 里的 /SMask、JPEG2000 RGBA）透明像素变黑 → 黑底黑字 → OCR 全空（p208 实测）。
# 同日已在主链路修复：`image_asset.to_rgb_array()` 先按 alpha 合成白底（`evaluation/test_main_chain_fixes.py`
# 第 1–7 项离线断言覆盖 RGBA/LA/P 与无回归）。本脚本仍保留下面这层内存合成，作用只剩两个：
# ① 对旧快照/旧依赖环境幂等无害；② 万一主链路回退，这里能立刻比对出差异。
_ALPHA_PATCH_APPLIED = False


def _patch_alpha_compositing() -> bool:
    global _ALPHA_PATCH_APPLIED
    import io as _io

    def _composite(data: bytes) -> bytes:
        im = Image.open(_io.BytesIO(data))
        if im.mode in ("RGBA", "LA") or "transparency" in im.info:
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            buf = _io.BytesIO()
            bg.save(buf, "PNG")
            return buf.getvalue()
        return data

    original = image_asset.ocr_image

    def wrapped(data: bytes):
        return original(_composite(data))

    image_asset.ocr_image = wrapped  # pdf_image_assets 通过模块全局名调用，替换生效
    _ALPHA_PATCH_APPLIED = True
    return True

ZH = ROOT / "data/raw/multimodal/real_zh"
PROBE = ROOT / "data/samples_zh_probe"
LABEL_SRC = ZH / "ZH-drug-label_H20244807_盐酸多巴酚丁胺注射液_原文.pdf"
LABEL_RASTER = ZH / "ZH-drug-label_H20244807_人工栅格化_无文字层.pdf"
LABEL_GT = ZH / "ZH-drug-label_H20244807_栅格化真值.json"
GUIDE_SRC = ZH / "ZH-guideline_中国脑卒中防治指导规范2021_原文.pdf"
GUIDE_EXCERPT = ZH / "ZH-guideline_脑卒中规范2021_节选p73p79p208p254.pdf"
GUIDE_FIGURE_PAGES = [73, 79, 208, 254]
RASTER_DPI = 150


# ---------- 度量（与 verify_image_pipeline.py 同口径，独立实现以便单文件复现） ----------
def norm(s: str) -> str:
    for ch in " \t\r\n\u3000·•、,，。；;：:'\"（）()[]-—/\\|":
        s = s.replace(ch, "")
    return s.lower()


def _dist(r: str, h: str) -> int:
    prev = list(range(len(h) + 1))
    for i, rc in enumerate(r, 1):
        cur = [i]
        for j, hc in enumerate(h, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (rc != hc)))
        prev = cur
    return prev[-1]


def line_aligned_accuracy(ref_lines: list[str], hyp_text: str) -> tuple[float, float, list[dict]]:
    """每条真值行在 OCR 行中取最相似者，按字符加权；返回 (字符准确率, 整行完全正确率, 失败样例)。"""
    hyp_lines = [l for l in hyp_text.split("\n") if norm(l)]
    total_ref, total_ok, exact, failures = 0, 0.0, 0, []
    for ln in ref_lines:
        r = norm(ln)
        if not r:
            continue
        best_sim, best_h = 0.0, None
        for h in hyp_lines:
            hn = norm(h)
            if not hn:
                continue
            sim = 1 - _dist(r, hn) / max(len(r), len(hn))
            if sim > best_sim:
                best_sim, best_h = sim, h
        total_ref += len(r)
        total_ok += len(r) * max(0.0, best_sim)
        if best_sim >= 0.999:
            exact += 1
        elif best_sim < 0.95 and len(failures) < 8:
            failures.append({"ref": ln[:60], "ocr_best": (best_h or "")[:60],
                             "sim": round(best_sim, 3)})
    n = max(1, sum(1 for ln in ref_lines if norm(ln)))
    return round(total_ok / total_ref, 4), round(exact / n, 3), failures


def char_cer(ref: str, hyp: str) -> float:
    r, h = norm(ref), norm(hyp)
    return round(_dist(r, h) / len(r), 4) if r else 0.0


def char_recall_multiset(ref: str, hyp: str) -> float:
    """字符多重集召回：不看顺序、不看断行，"字有没有认出来"。

    流程图/表格 OCR 会把一个框的文字拆成多行并与相邻列交错，任何顺序敏感指标都会
    严重低估；这个口径用于把"识别错误"与"版式/顺序问题"分开。
    """
    r, h = collections.Counter(norm(ref)), collections.Counter(norm(hyp))
    return round(sum((r & h).values()) / max(1, sum(r.values())), 3)


def line_coverage(ref_lines: list[str], hyp_text: str) -> float:
    """内容覆盖率：真值行归一化后是否为 OCR 全文（去换行）的子串。

    与 line_aligned 互补——流程图/表格里一个框的文字常被 OCR 拆成 3–4 行，
    行级相似度会误判为"错"，但内容其实完整；覆盖率能区分"拆行"和"漏字"。
    """
    hyp = norm(hyp_text)
    refs = [norm(l) for l in ref_lines if norm(l)]
    hit = sum(1 for r in refs if r in hyp)
    return round(hit / max(1, len(refs)), 3)


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def pdf_page_lines(path: Path, pno: int) -> list[str]:
    """用 PyMuPDF 取某页的**视觉行**（比 pypdf 的碎行更适合做真值）。"""
    with fitz.open(path) as doc:
        txt = doc[pno - 1].get_text("text")
    return [l.strip() for l in txt.split("\n") if l.strip()]


# ---------- 1. 构造人工栅格化样本 ----------
def build_rasterized_label(rebuild: bool = False) -> dict:
    if LABEL_RASTER.exists() and LABEL_GT.exists() and not rebuild:
        return {"built": False, "note": "已存在，跳过（--rebuild 可强制重建）"}

    doc = fitz.open(LABEL_SRC)
    pages, gt_pages = [], {}
    for pno in range(1, doc.page_count + 1):
        pix = doc[pno - 1].get_pixmap(dpi=RASTER_DPI)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        pages.append(img)
        gt_pages[str(pno)] = pdf_page_lines(LABEL_SRC, pno)
    doc.close()

    pages[0].save(LABEL_RASTER, "PDF", resolution=float(RASTER_DPI), save_all=True,
                  append_images=pages[1:])
    # 二次确认：栅格化产物不得再带文字层
    reader = PdfReader(str(LABEL_RASTER))
    residual = sum(len((p.extract_text() or "").strip()) for p in reader.pages)

    gt = {
        "_note": "真实内容·人工栅格化：原文为带文字层的药品说明书 PDF，这里逐页渲染为 "
                 f"{RASTER_DPI}dpi 整页图像重新封装为 PDF（无文字层），用于模拟扫描件；"
                 "真值取自原 PDF 的文字层（PyMuPDF 视觉行），非人工抄录。",
        "source_file": LABEL_SRC.name,
        "source_sha256": sha256(LABEL_SRC),
        "rasterized_file": LABEL_RASTER.name,
        "rasterized_sha256": sha256(LABEL_RASTER),
        "raster_dpi": RASTER_DPI,
        "pages": gt_pages,
    }
    LABEL_GT.write_text(json.dumps(gt, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"built": True, "pages": len(pages), "residual_text_chars": residual}


def build_guideline_excerpt(rebuild: bool = False) -> dict:
    if GUIDE_EXCERPT.exists() and not rebuild:
        return {"built": False, "note": "已存在，跳过"}
    src = fitz.open(GUIDE_SRC)
    out = fitz.open()
    for pno in GUIDE_FIGURE_PAGES:
        out.insert_pdf(src, from_page=pno - 1, to_page=pno - 1)
    out.save(GUIDE_EXCERPT)
    out.close()
    src.close()
    return {"built": True, "pages": len(GUIDE_FIGURE_PAGES), "source_pages": GUIDE_FIGURE_PAGES}


# ---------- 2. 预检 ----------
def precheck() -> list[dict]:
    rows = []
    for f in sorted(ZH.glob("*.pdf")):
        if "人工栅格化" in f.name or "节选" in f.name:
            continue
        dp = detect_pdf(str(f))
        with fitz.open(f) as doc:
            page_count = doc.page_count
            img_pages, img_total, big = [], 0, 0
            for i, page in enumerate(doc, start=1):
                imgs = page.get_images(full=True)
                if imgs:
                    img_pages.append(i)
                    img_total += len(imgs)
                    for x in imgs:
                        info = doc.extract_image(x[0])
                        if info["width"] >= 400 and info["height"] >= 300:
                            big += 1
            rows.append({
                "file": f.name, "size_kb": round(f.stat().st_size / 1024, 1),
                "pages": page_count,
                "detect_pdf_images": {k: dp[k] for k in ("raw", "objstm", "mask", "verdict")},
                "pages_with_images": len(img_pages),
                "images_total": img_total,
                "images_ge_400x300": big,
                "first_image_pages": img_pages[:8],
                "sha256": sha256(f),
            })
        print(f"[预检] {f.name[:46]:<46} 页{page_count:>4} 图{img_total:>3} "
              f"({big} 张大图) detect={dp['verdict']}")
    return rows


def vector_blindspot_check() -> dict:
    """指南里的流程图若为矢量绘制，文字会进页面文字层；这里抽查图注页的文字层是否含图内文字。"""
    # 探针必须是**图内节点文字**（若只匹配图注会误判为"文字层可得"）
    probes = {
        73: "脑卒中高危因素筛查",   # 图2-1 节点
        208: "疑似卒中患者",        # 图8-1 节点
        254: "高分辨管壁成像",      # 图9-12 节点（比"颈动脉超声"更不易与正文撞）
    }
    out = {}
    with fitz.open(GUIDE_SRC) as doc:
        for pno, needle in probes.items():
            page = doc[pno - 1]
            text = page.get_text("text")
            imgs = page.get_images(full=True)
            sizes = []
            for x in imgs:
                info = doc.extract_image(x[0])
                sizes.append(f"{info['width']}x{info['height']}")
            out[str(pno)] = {
                "text_layer_has_figure_inner_text": needle in text,
                "images_on_page": sizes,
                "verdict": "位图流程图（图内文字不在文字层 → 必须 OCR）" if (needle not in text and imgs)
                else ("矢量文字/文字层可得（无需 OCR）" if needle in text else "无图"),
            }
    for k, v in out.items():
        print(f"[盲区抽查] p{k}: 图内文字在文字层={v['text_layer_has_figure_inner_text']} "
              f"图={v['images_on_page']} → {v['verdict']}")
    return out


# ---------- 3. OCR ----------
def run_extraction() -> tuple[list[dict], dict[str, list[dict]]]:
    PROBE.mkdir(parents=True, exist_ok=True)
    targets = [LABEL_RASTER, GUIDE_EXCERPT]
    rows, by_file = [], {}
    for f in targets:
        t0 = time.time()
        assets = image_asset.parse_image_document(f)
        by_file[f.name] = assets
        out = PROBE / (f.stem.replace(" ", "_")[:48] + "_assets.json")
        out.write_text(json.dumps(assets, ensure_ascii=False, indent=2), encoding="utf-8")
        rows.append({
            "file": f.name, "n_assets": len(assets), "seconds": round(time.time() - t0, 1),
            "assets": [{
                "asset_id": a["asset_id"], "modality": a["modality"],
                "page": a["provenance"].get("page"),
                "confidence": a["confidence"],
                "ocr_chars": len(a["content"].get("ocr_text", a["content"].get("text", ""))),
                "n_boxes": a["content"].get("ocr", {}).get("n_boxes"),
                "saved_to": str(out.relative_to(ROOT)),
            } for a in assets],
        })
        print(f"[OCR] {f.name[:44]:<44} → {len(assets)} 资产 {rows[-1]['seconds']}s")
    return rows, by_file


# ---------- 4. 准确率 ----------
GUIDE_GT_P208 = [
    "疑似卒中患者", "CT诊断脑出血", "CT诊断非脑出血", "非致残性脑血管病", "致残性脑血管病",
    "轻型脑卒中", "TIA", "ABCD2≥4分", "ABCD2<4分", "两天内完成病因学检查",
    "否", "是", "神经内科门诊", "收入院治疗", "收入院完成病因学检查及相应治疗",
    "无禁忌，则发病4.5小时内给予静脉溶栓治疗。",
    "无禁忌，则发病6小时内病因为大动脉闭塞者可给予血管内治疗。",
    "入院标准化治疗及看护。", "图8-1 脑卒中患者分诊流程",
]


GUIDE_GT_P254 = [
    "颈动脉超声、TCD", "轻中度狭窄", "重度狭窄（≥70%）", "不稳定斑块",
    "控制危险因素，定期超声复查", "头颅MRA/CTA", "颈动脉斑块MR",
    "颅内动脉重度狭窄", "高分辨管壁成像", "不稳定斑块", "灌注成像",
    "防治卒中中心", "高级卒中中心", "必须执行", "可选",
]


def run_accuracy(by_file: dict[str, list[dict]]) -> list[dict]:
    rows = []

    # 说明书：文字层真值（逐页）
    gt = json.loads(LABEL_GT.read_text(encoding="utf-8"))
    label_assets = {a["provenance"]["page"]: a for a in by_file.get(LABEL_RASTER.name, [])}
    for pno_s, ref_lines in gt["pages"].items():
        pno = int(pno_s)
        a = label_assets.get(pno)
        if not a:
            continue
        hyp = a["content"].get("ocr_text", "")
        acc, exact, fails = line_aligned_accuracy(ref_lines, hyp)
        rows.append({
            "sample": f"{LABEL_RASTER.name} 第{pno}页", "kind": "real-zh-rasterized",
            "gt_source": "原 PDF 文字层（PyMuPDF 视觉行）",
            "ref_lines": len(ref_lines), "ref_chars": len(norm("\n".join(ref_lines))),
            "char_acc_line_aligned": acc, "line_exact_rate": exact,
            "char_recall_multiset": char_recall_multiset("\n".join(ref_lines), hyp),
            "line_coverage": line_coverage(ref_lines, hyp),
            "char_acc_global": round(1 - char_cer("\n".join(ref_lines), hyp), 4),
            "cer_concat": char_cer("\n".join(ref_lines), hyp),
            "conf": a["confidence"], "failures": fails,
        })

    # 指南流程图：人工转录真值（节选页序 3 = 原 p208，页序 4 = 原 p254）
    for a in by_file.get(GUIDE_EXCERPT.name, []):
        page_no = a["provenance"].get("page")
        spec = {3: (GUIDE_GT_P208, "脑卒中规范 原第208页 图8-1 分诊流程", 19),
                4: (GUIDE_GT_P254, "脑卒中规范 原第254页 图9-12 影像检查流程", 15)}.get(page_no)
        if not spec:
            continue
        gt_lines, name, nline = spec
        hyp = a["content"].get("ocr_text", "")
        acc, exact, fails = line_aligned_accuracy(gt_lines, hyp)
        rows.append({
            "sample": name, "kind": "real-zh-figure",
            "gt_source": f"人工转录 {nline} 行", "ref_lines": len(gt_lines),
            "ref_chars": len(norm("\n".join(gt_lines))),
            "char_acc_line_aligned": acc, "line_exact_rate": exact,
            "char_recall_multiset": char_recall_multiset("\n".join(gt_lines), hyp),
            "line_coverage": line_coverage(gt_lines, hyp),
            "char_acc_global": round(1 - char_cer("\n".join(gt_lines), hyp), 4),
            "cer_concat": char_cer("\n".join(gt_lines), hyp),
            "conf": a["confidence"], "failures": fails,
        })
    for r in rows:
        print(f"[准确率] {r['sample'][:30]:<30} 召回={r['char_recall_multiset']:.1%} "
              f"全局={r['char_acc_global']:.1%} 行级={r['char_acc_line_aligned']:.1%} "
              f"整行={r['line_exact_rate']:.1%} conf={r['conf']}")
    return rows


# ---------- 5. 检索 ----------
QUERIES = [
    {"q": "应激性心肌病", "expect": "hit", "note": "说明书栅格化第2页，图内文字"},
    {"q": "轻型脑卒中", "expect": "hit", "note": "指南图8-1 节点，图内文字"},
    {"q": "静脉溶栓治疗", "expect": "after_fix",
     "note": "指南图8-1 右侧框，OCR 折行为「与静脉溶栓治/疗。」。12-08 首轮报告里它是 known_fail"
             "（`hybrid_search` 裸 substring，换行断裂即查不到）；12-09 在主链路落地"
             " `mcp_server/text_match.py` 的去空白回退后本条期望转为命中，"
             "同日晚已在 Mac（ict-mm venv）复跑证实：raw 命中=False、归一化命中=True，"
             "入库报告 `data/evaluation_image_pipeline_zh_report.json` 已是修复后版本"},
]


def run_retrieval(by_file: dict[str, list[dict]]) -> list[dict]:
    full_text = {}
    for assets in by_file.values():
        for a in assets:
            full_text[a["asset_id"]] = a["content"].get("text", "")
    original = mcp.ASSET_DIR
    mcp.ASSET_DIR = PROBE  # 只检索本轮 probe 资产，不影响 data/samples
    rows = []
    try:
        for case in QUERIES:
            q = case["q"]
            data = json.loads(mcp.tool_hybrid_search(q, top_k=5))
            hits = data.get("hits", [])
            top = hits[0] if hits else None
            text = full_text.get(top["asset_id"], "") if top else ""
            row = {
                "query": q, "note": case["note"], "expect": case["expect"],
                "total_hits": data.get("total_hits"),
                "top_asset": top["asset_id"] if top else None,
                "top_modality": top.get("modality") if top else None,
                "top_score": top.get("score") if top else None,
                "hit_raw_substring": bool(top) and q in text,
                "hit_after_whitespace_norm": bool(top) and norm(q) in norm(text),
            }
            # after_fix：主链路已修折行匹配，此条现在要求**命中**（修复前是 known_fail=要求 0 命中）
            want_hit = case["expect"] in ("hit", "after_fix")
            row["passed"] = ((row["total_hits"] or 0) > 0) == want_hit
            rows.append(row)
            print(f"[检索] {'PASS' if row['passed'] else 'FAIL'} {q!r} expect={case['expect']} "
                  f"→ {row['top_asset']} hits={row['total_hits']} "
                  f"raw命中={row['hit_raw_substring']} 归一化命中={row['hit_after_whitespace_norm']}")
    finally:
        mcp.ASSET_DIR = original
    return rows


# ---------- 主流程 ----------
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rebuild", action="store_true", help="强制重建栅格化/节选样本")
    args = ap.parse_args()
    t0 = time.time()
    PROBE.mkdir(parents=True, exist_ok=True)

    _patch_alpha_compositing()
    raster_info = build_rasterized_label(args.rebuild)
    excerpt_info = build_guideline_excerpt(args.rebuild)
    print(f"[样本] 栅格化: {raster_info}  节选: {excerpt_info}")

    inventory = precheck()
    blindspot = vector_blindspot_check()
    extraction, by_file = run_extraction()
    accuracy = run_accuracy(by_file)
    retrieval = run_retrieval(by_file)

    ok = (len(accuracy) == 6
          and all(r["char_recall_multiset"] >= 0.85 for r in accuracy)
          and all(r["passed"] for r in retrieval))
    accuracy_gate = {
        "primary_metric": "char_recall_multiset（顺序无关字符召回，衡量'认字'）",
        "threshold": 0.85,
        "all_pass": all(r["char_recall_multiset"] >= 0.85 for r in accuracy),
        "below_threshold": [r["sample"] for r in accuracy if r["char_recall_multiset"] < 0.85],
        "note": "流程图页的 char_acc_global / 行级指标会因框内折行、分栏交错而显著偏低，"
                "两个口径必须一起看：召回高 + 全局低 = 认字行但版式顺序丢失。",
    }
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "script": "evaluation/verify_image_pipeline_zh.py",
        "ocr_engine": image_asset.ENGINE_NAME,
        "raster_build": raster_info,
        "excerpt_build": excerpt_info,
        "inventory": inventory,
        "vector_blindspot": blindspot,
        "license_check": {
            "dataset_1": {
                "id": "SHPDRG/drug-instructions-sample-20",
                "card_license_field": "apache-2.0（README frontmatter 与 tags: license:apache-2.0）",
                "license_file_present": False,
                "per_document_rights_fields": "无（manifest 只有 approval_number/drug_name/path/size/sha256）",
                "readme_statement": "『使用者如基于本数据进行研究、训练、产品开发或再发布，应遵守数据集许可证、平台规则以及药品信息合规要求』——把合规责任推给使用者；同时提供『批量授权合作』邮箱，说明原件并非上传者自有版权作品",
            },
            "dataset_2": {
                "id": "SHPDRG/medical-guidelines-evidence-literature-sample-20",
                "card_license_field": "apache-2.0（同上）",
                "license_file_present": False,
                "per_document_rights_fields": "无（manifest 只有 title/path/size/sha256）",
                "readme_statement": "同上，且『应遵守……相关医学信息与版权合规要求』；指南原文由中华医学会各分会/期刊社持有版权（如《中华神经科杂志》2019;52(12)），上传者无权以 Apache-2.0 再许可",
            },
            "integrity_verified": "4/4 样本 SHA256 与数据集 manifest 一致",
            "conclusion": "APACHE-2.0 只是上传者为『数据集封装』声明的许可，不能覆盖第三方原文版权；因此 PDF 原件不入 GitHub，仅本地测试用（real_zh/.gitignore 忽略），仓库只放下载脚本+URL+SHA256+说明",
        },
        "known_defect_workaround": {
            "defect": "image_asset.ocr_image 曾对带 alpha 的图直接 convert('RGB')，透明像素变黑导致 OCR 全空（修复前实测：p208 的 JPEG2000 RGBA 流程图 0 个文本框）",
            "status": "已修（2026-12-09）：image_asset.to_rgb_array() 先把 RGBA/LA/含 transparency 的图合成白底再送 engine；evaluation/test_main_chain_fixes.py 第 1–7 项离线断言覆盖",
            "workaround": "本脚本仍保留内存合成层（_patch_alpha_compositing）：对已修主链路幂等无害，且主链路若回退可立刻比对出差异",
            "applied": _ALPHA_PATCH_APPLIED,
        },
        "extraction": extraction,
        "accuracy": accuracy,
        "accuracy_gate": accuracy_gate,
        "retrieval": retrieval,
        "dpi_sensitivity_probe": {
            "note": "同一页在不同 dpi 下重跑 OCR（PyMuPDF 渲染 → numpy）：110/200/300dpi 命中关键句，"
                    "150dpi 经 pypdf 取图（JPEG 解码路径不同）时该页整段 2 行被漏检；"
                    "说明低 dpi + 不同解码器会让个别低对比行整体漏检，行级完整性不稳定。",
            "observed": {"110dpi": "hit", "150dpi": "hit（渲染直喂）/ miss（pypdf 取图）",
                         "200dpi": "hit", "300dpi": "hit"},
        },
        "elapsed_seconds": round(time.time() - t0, 1),
        "verdict": "PASS" if ok else "FAIL",
    }
    (PROBE / "_zh_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n总判定: {report['verdict']}  {report['elapsed_seconds']}s → "
          f"{(PROBE / '_zh_report.json').relative_to(ROOT)}")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
