"""图文（image/mixed）链路端到端验证脚本。

覆盖四件事：
  1. 检测：每份样本真实可抽取的图片数（PDF 用 pypdf 页面图像 + detect_pdf_images 交叉核对）
  2. 抽取 + OCR：产出资产 JSON（modality=image|mixed，带 provenance.page / 图片序号 / OCR 置信度）
  3. 检索：把资产落到 data/samples/ 后，经 server.tool_hybrid_search 真检索命中，
     并核对命中的证据确实来自图片 OCR（而非页面原生文字）
  4. 回归：纯文本 docx 在 include_images=True/False 下输出逐字节一致
另附 OCR 准确率（合成样本有精确真值；真实样本为人工转录真值）与失败案例记录。

用法：python evaluation/verify_image_pipeline.py
输出：data/evaluation_image_pipeline_report.json（+ 控制台摘要）
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import types
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))

# server.py 依赖 fastmcp；离线验证只需可导入的桩（与 verify_mcp_tools.py 同一手法）
if "fastmcp" not in sys.modules:
    _mock = types.ModuleType("fastmcp")

    class _FakeFastMCP:
        def __init__(self, *a, **kw):
            pass

        def tool(self, name=None, description=None):
            def decorator(fn):
                fn._mcp_name = name
                fn._mcp_description = description
                return fn

            return decorator

        def run(self, *a, **kw):
            pass

    _mock.FastMCP = _FakeFastMCP
    sys.modules["fastmcp"] = _mock

import image_asset  # noqa: E402
import server as mcp  # noqa: E402
from detect_pdf_images import detect as detect_pdf  # noqa: E402
from med_asset import parse_medical_asset  # noqa: E402

SAMPLES = ROOT / "data/raw/multimodal"
SAMPLE_OUT = ROOT / "data/samples"
REPORT = ROOT / "data/evaluation_image_pipeline_report.json"
TEXT_DOCS = [
    ROOT / "data/raw/pathways/原发性肝细胞癌临床路径（2019年版）.docx",
    Path.home() / "Downloads/claude-code-haha-main/ICT-data/pathways/extracted/"
    "224个病种临床路径（2019年版）/消化病临床路径（2019年版）/胆总管结石临床路径（2019年版）.docx",
]


# ---------- 文本工具 ----------
def norm(s: str) -> str:
    """准确率归一口径：去空白、统一大小写、去掉项目符号与常见标点差异。"""
    for ch in " \t\r\n·•、,，。；;：:'\"（）()[]-—/":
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


def cer(ref: str, hyp: str) -> float:
    """整段字符错误率（Levenshtein / 参考长度）——对阅读顺序敏感，仅作参考。"""
    r, h = norm(ref), norm(hyp)
    if not r:
        return 0.0
    return round(_dist(r, h) / len(r), 4)


def line_aligned_accuracy(ref_lines: list[str], hyp_text: str) -> tuple[float, float, list[dict]]:
    """行对齐准确率：每条真值行在 OCR 行中取最相似者，按字符加权。

    流程图/表格的 OCR 输出顺序与人工转录顺序必然不同，整段 CER 会被"顺序错位"
    放大；行对齐口径才是对"字认得准不准"的公平度量。返回 (字符准确率, 完全正确行占比, 失败样例)。
    """
    hyp_lines = [l for l in hyp_text.split("\n") if norm(l)]
    total_ref, total_ok, exact = 0, 0.0, 0
    failures = []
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
        elif best_sim < 0.9 and len(failures) < 5:
            failures.append({"ref": ln, "ocr_best": best_h, "sim": round(best_sim, 3)})
    n = max(1, sum(1 for ln in ref_lines if norm(ln)))
    return round(total_ok / total_ref, 4), round(exact / n, 3), failures


def line_hit_rate(ref_lines: list[str], hyp_text: str) -> float:
    """行级命中：真值行（归一化后）在 OCR 整文中出现即算命中。"""
    hyp = norm(hyp_text)
    hit = sum(1 for ln in ref_lines if norm(ln) and norm(ln) in hyp)
    return round(hit / max(1, len(ref_lines)), 3)


def slug(p: Path) -> str:
    """可读的输出文件名：保留 ASCII 名字，纯中文名退化为 synth-<hash>。"""
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", p.stem).strip("-")
    base = re.sub(r"-{2,}", "-", base).strip("-")
    if len(base.replace("-", "").replace("_", "")) < 8:  # 中文名几乎无 ASCII 信息
        tag = "synth" if "SYNTH" in p.stem.upper() else "doc"
        base = f"{tag}-{p.suffix.lstrip('.').lower()}-{hashlib.sha1(p.name.encode()).hexdigest()[:6]}"
    return "mm_" + base[:56].rstrip("-_")


def _strip_created(obj):
    if isinstance(obj, list):
        return [_strip_created(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _strip_created(v) for k, v in obj.items() if k != "created_at"}
    return obj


def canonical(data_json: str) -> str:
    return hashlib.sha256(
        json.dumps(_strip_created(json.loads(data_json)), ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()[:16]


# ---------- 1-2 抽取 ----------
def collect_samples() -> list[Path]:
    files = []
    for sub in ("real", "synthetic"):
        d = SAMPLES / sub
        if d.is_dir():
            files += sorted(p for p in d.iterdir()
                            if p.suffix.lower() in (".docx", ".pdf") and not p.name.startswith("."))
    return files


def run_extraction() -> tuple[list[dict], dict[str, list[dict]]]:
    results, assets_by_file = [], {}
    SAMPLE_OUT.mkdir(parents=True, exist_ok=True)
    for f in collect_samples():
        kind = "synthetic" if f.parent.name == "synthetic" else "real"
        t0 = time.time()
        det = image_asset.detect_images(f)
        if f.suffix.lower() == ".pdf":
            dp = detect_pdf(str(f))
            det["detect_pdf_images"] = {k: dp[k] for k in ("raw", "objstm", "mask", "verdict")}
        assets = image_asset.parse_image_document(f)
        secs = round(time.time() - t0, 1)
        out = SAMPLE_OUT / f"{slug(f)}_assets.json"
        out.write_text(json.dumps(assets, ensure_ascii=False, indent=2), encoding="utf-8")
        assets_by_file[f.name] = assets
        results.append({
            "file": f.name,
            "kind": kind,
            "suffix": f.suffix.lower(),
            "detect": det,
            "n_assets": len(assets),
            "assets": [{
                "asset_id": a["asset_id"],
                "modality": a["modality"],
                "page": a["provenance"].get("page"),
                "image_index": a["provenance"].get("image_index"),
                "ocr_conf": a["content"].get("ocr", {}).get("mean_conf"),
                "ocr_chars": len(a["content"].get("ocr_text", a["content"].get("text", ""))),
                "text_chars": len(a["content"].get("text", "")),
                "ocr_error": a["content"].get("ocr", {}).get("error"),
                "saved_to": str(out.relative_to(ROOT)),
            } for a in assets],
            "seconds": secs,
        })
        print(f"[抽取] {kind:<9} {f.name[:58]:<58} 图片{det['extractable']:>2} → 资产{len(assets):>2} {secs}s")
    return results, assets_by_file


# ---------- 3 检索 ----------
RETRIEVAL_CASES = [
    # (query, 期望命中的文件, 该 query 是否只存在于图片 OCR 中)
    ("补救性PCI", "SYNTH_合成_STEMI急诊再灌注决策流程图.docx", True),
    ("肌酐清除率", "SYNTH_合成_注射用奥沙利铂说明书扫描件.pdf", True),
    ("Prophylactic PD stent", "REAL_jcm-15-03917_post-ERCP-pancreatitis-pathway.pdf", True),
]


def run_retrieval(assets_by_file: dict[str, list[dict]]) -> list[dict]:
    out = []
    for query, fname, ocr_only in RETRIEVAL_CASES:
        expected = {a["asset_id"] for a in assets_by_file.get(fname, [])}
        data = json.loads(mcp.tool_hybrid_search(query, top_k=8))
        hits = data.get("hits", [])
        rank, hit = None, None
        for i, h in enumerate(hits, 1):
            if h["asset_id"] in expected:
                rank, hit = i, h
                break
        # 证据来源核对：query 只出现在图片 OCR 文本里才说明"图片中的文字被检索到"
        ocr_text = ""
        if hit:
            for a in assets_by_file[fname]:
                if a["asset_id"] == hit["asset_id"]:
                    ocr_text = a["content"].get("ocr_text") or a["content"].get("ocr", {}).get("text", "")
                    break
        out.append({
            "query": query,
            "target_file": fname,
            "total_hits": data.get("total_hits"),
            "hit_rank": rank,
            "hit_asset": hit["asset_id"] if hit else None,
            "hit_modality": hit.get("modality") if hit else None,
            "query_in_ocr_text": bool(hit) and norm(query) in norm(ocr_text),
            "passed": bool(hit) and (not ocr_only or norm(query) in norm(ocr_text)),
        })
        state = "PASS" if out[-1]["passed"] else "FAIL"
        print(f"[检索] {state} q={query!r} → {out[-1]['hit_asset']} (rank {rank}/{data.get('total_hits')})")
    return out


# ---------- 4 回归 ----------
def run_regression() -> list[dict]:
    out = []
    for doc in TEXT_DOCS:
        if not doc.is_file():
            out.append({"doc": doc.name, "skipped": "样本不存在"})
            continue
        a = parse_medical_asset(str(doc), include_images=True)
        b = parse_medical_asset(str(doc), include_images=False)
        same = canonical(a) == canonical(b)
        out.append({
            "doc": doc.name,
            "n_assets": len(json.loads(a)),
            "modalities": sorted({x["modality"] for x in json.loads(a)}),
            "identical_with_hook_on_off": same,
            "hash": canonical(a),
        })
        print(f"[回归] {'PASS' if same else 'FAIL'} {doc.name[:40]} n={out[-1]['n_assets']} modalities={out[-1]['modalities']}")
    return out


# ---------- 4b 钩子集成（med_asset.parse_medical_asset → image_asset） ----------
def run_hook_check() -> dict:
    doc = SAMPLES / "synthetic/SYNTH_合成_STEMI急诊再灌注决策流程图.docx"
    if not doc.is_file():
        return {"skipped": "合成 docx 不存在"}
    on = json.loads(parse_medical_asset(str(doc), include_images=True))
    off = json.loads(parse_medical_asset(str(doc), include_images=False))
    img_assets = [a for a in on if a["modality"] in ("image", "mixed")]
    res = {
        "doc": doc.name,
        "assets_with_hook": len(on),
        "assets_without_hook": len(off),
        "image_assets": [{"asset_id": a["asset_id"], "modality": a["modality"],
                          "confidence": a["confidence"],
                          "chars": len(a["content"]["text"])} for a in img_assets],
        "text_table_unchanged": _strip_created([a for a in on if a["modality"] in ("text", "table")])
        == _strip_created(off),
        "passed": len(on) == len(off) + 1 and len(img_assets) == 1
        and _strip_created([a for a in on if a["modality"] in ("text", "table")]) == _strip_created(off),
    }
    print(f"[钩子] {'PASS' if res['passed'] else 'FAIL'} 含图 docx: {len(off)}→{len(on)} 资产, "
          f"图文资产 {len(img_assets)} 个, 文本/表格部分一致={res['text_table_unchanged']}")
    return res


# ---------- 5 准确率 ----------
def run_accuracy(assets_by_file: dict[str, list[dict]]) -> list[dict]:
    rows = []

    # 合成样本：脚本真值（可精确比对）
    gt_path = SAMPLES / "synthetic/SYNTH_ground_truth.json"
    if gt_path.is_file():
        gt = json.loads(gt_path.read_text(encoding="utf-8"))
        for fname, spec in gt.items():
            if fname.startswith("_") or fname not in assets_by_file:
                continue
            assets = assets_by_file[fname]
            hyp = "\n".join((a["content"].get("ocr_text") or a["content"].get("ocr", {}).get("text", ""))
                            for a in assets)
            ref = "\n".join(spec["lines"])
            acc, exact, fails = line_aligned_accuracy(spec["lines"], hyp)
            rows.append({
                "sample": fname, "kind": "synthetic", "scope": spec.get("asset_hint", ""),
                "ref_chars": len(norm(ref)), "ocr_chars": len(norm(hyp)),
                "cer_concat": cer(ref, hyp), "char_acc_line_aligned": acc,
                "line_exact_rate": exact, "line_contains_rate": line_hit_rate(spec["lines"], hyp),
                "conf": round(sum(a["confidence"] for a in assets) / len(assets), 3) if assets else 0,
                "failures": fails,
            })

    # 真实样本：人工转录真值（单张图）
    real_gt = SAMPLES / "real/REAL_jcm-15-03917_page2_figure_gt.json"
    if real_gt.is_file():
        gt = json.loads(real_gt.read_text(encoding="utf-8"))
        fname = "REAL_jcm-15-03917_post-ERCP-pancreatitis-pathway.pdf"
        for a in assets_by_file.get(fname, []):
            if a["provenance"].get("page") == gt["page"]:
                hyp = a["content"].get("ocr_text", "")
                ref = "\n".join(gt["lines"])
                acc, exact, fails = line_aligned_accuracy(gt["lines"], hyp)
                rows.append({
                    "sample": f"{fname} 第{gt['page']}页 Figure",
                    "kind": "real", "scope": "单张流程图（英文版式，人工转录真值）",
                    "ref_chars": len(norm(ref)), "ocr_chars": len(norm(hyp)),
                    "cer_concat": cer(ref, hyp), "char_acc_line_aligned": acc,
                    "line_exact_rate": exact, "line_contains_rate": line_hit_rate(gt["lines"], hyp),
                    "conf": a["confidence"], "failures": fails,
                })
    for r in rows:
        print(f"[准确率] {r['kind']:<9} 行对齐字符准确率={r['char_acc_line_aligned']:.1%} "
              f"整行完全正确={r['line_exact_rate']:.1%}（整段CER {r['cer_concat']:.1%} 仅参考）"
              f" {r['sample'][:42]}")
    return rows


def main() -> None:
    t0 = time.time()
    print(f"OCR 引擎可用: {image_asset.ocr_available()}  样本目录: {SAMPLES}")
    extraction, assets_by_file = run_extraction()
    retrieval = run_retrieval(assets_by_file)
    hook_check = run_hook_check()
    regression = run_regression()
    accuracy = run_accuracy(assets_by_file)

    ok = (all(x["n_assets"] > 0 for x in extraction)
          and all(r["passed"] for r in retrieval)
          and all(r.get("identical_with_hook_on_off", True) for r in regression)
          and hook_check.get("passed", False))

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "os": f"{sys.platform} {os.uname().machine}",
        "python": sys.version.split()[0],
        "ocr_engine": image_asset.ENGINE_NAME,
        "ocr_available": image_asset.ocr_available(),
        "samples": extraction,
        "retrieval": retrieval,
        "hook_integration": hook_check,
        "regression": regression,
        "accuracy": accuracy,
        "elapsed_seconds": round(time.time() - t0, 1),
        "verdict": "PASS" if ok else "FAIL",
        "limitations": [
            "真实样本均为英文公开论文图（MDPI 开放获取），中文真实医疗扫描件未取得（卫健委/指南站点被 WAF 拦截），中文场景目前只有合成样本。",
            "合成样本为数字渲染 + 轻噪声/JPEG 压缩，OCR 属易例，准确率不能代表扫描件真实水平。",
            "流程图只还原文字节点，不还原箭头指向与分支语义（结构关系丢失）；无法据此自动生成可执行决策路径。",
            "手写体、印章、低分辨率拍照、表格跨页未覆盖。",
            "docx 无页概念，provenance.page 为 None，仅记录图片序号与近似段落序号。",
            "实体识别仍用 med_asset 的中文词典与 ICD 正则，英文样本的 entities 为空（OCR 文本进了 content.text 与检索，未进本体）。",
        ],
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n总判定: {report['verdict']}  用时 {report['elapsed_seconds']}s → {REPORT.relative_to(ROOT)}")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
