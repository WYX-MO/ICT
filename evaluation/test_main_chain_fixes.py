"""两处主链路小修的离线单元测试（**不需要 OCR 引擎、不需要网络、不需要 mcp 包**）。

为什么这样测：`server.py` 顶部 `from fastmcp import FastMCP`，本机没装 MCP 依赖时导入即
失败；`image_asset.ocr_image` 又依赖 rapidocr 模型。于是把两处修复的**规则本身**下沉为
无依赖函数（`text_match.token_matches`、`image_asset.to_rgb_array`），主链路调用它们——
测试跑的是生产代码路径，而不是"照着改一遍的副本"。

覆盖的缺陷（来源：`evaluation/verify_image_pipeline_zh.py` 2026-12-09 实测记录）：
  1. `ocr_image` 原先对带 alpha 的图 `convert("RGB")`，透明像素变黑 → 深色文字落进黑底 →
     整页 0 个文本框（p208 复现）。现改为先合成白底。
  2. `hybrid_search` 原先裸 substring，OCR 折行把整词切成两段即查不到（当时保留为
     known_fail）。现对中文 token 增加"去空白后匹配"的回退。
每条都带**反向断言**：旧行为确实会失败/确实会误报，否则测试等于没测。

用法：python3 evaluation/test_main_chain_fixes.py
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from image_asset import to_rgb_array  # noqa: E402
from text_match import compact, is_cjk_ish, token_matches  # noqa: E402

PASS, FAIL = "PASS", "FAIL"
results: list[tuple[str, str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    results.append((PASS if cond else FAIL, name, detail))


def rgba_doc_page(dark=(40, 40, 40), size=(120, 60)) -> Image.Image:
    """模拟"透明背景 + 深色文字"的说明书栅格件。"""
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    for x in range(10, 60):          # 一条笔画
        for y in range(20, 40):
            img.putpixel((x, y), (*dark, 255))
    return img


def test_rgba() -> None:
    img = rgba_doc_page()
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    loaded = Image.open(io.BytesIO(buf.getvalue()))

    old = np.asarray(loaded.convert("RGB"))          # 修复前的输入
    new = to_rgb_array(loaded)                        # 修复后的输入
    check("RGBA 旧行为确实把背景压成黑（反向断言）",
          old.mean() < 60, f"旧均值 {old.mean():.1f}（透明→黑）")
    check("RGBA 合成白底后背景为亮底（OCR 可用）",
          new.mean() > 200, f"新均值 {new.mean():.1f}")
    check("笔画像素被保留（不是整页涂白）",
          tuple(int(v) for v in new[25, 30]) == (40, 40, 40), str(new[25, 30]))
    check("输出形状/类型符合 OCR 输入约定",
          new.shape == (60, 120, 3) and new.dtype == np.uint8,
          f"dtype={new.dtype} shape={new.shape}")

    la = Image.new("LA", (40, 20), (0, 0))
    la.putpixel((5, 5), (200, 128))
    out_la = to_rgb_array(la)
    blended = int(out_la[5, 5][0])
    check("半透明像素按 alpha 混合（既非丢弃也非原值）",
          200 < blended < 255, f"像素值 {blended}（期望 ≈227 = 255+(200−255)·128/255）")
    check("LA 模式同样走白底合成", out_la.shape[-1] == 3 and out_la.mean() > 200,
          f"均值 {out_la.mean():.1f}")

    p = Image.new("P", (20, 20))
    p.putpalette([0, 0, 0, 255, 255, 255])
    p.paste(1, (0, 0, 20, 20))
    p.info["transparency"] = 1
    out_p = to_rgb_array(p)
    check("P 模式含 transparency 时按透明处理（不崩溃）", out_p.mean() > 200,
          f"均值 {out_p.mean():.1f}")

    rgb = Image.new("RGB", (30, 30), (10, 200, 30))
    check("无 alpha 的 RGB 结果与原 convert 一致（无回归）",
          np.array_equal(to_rgb_array(rgb), np.asarray(rgb.convert("RGB"))), "")


FOLDED = "行经皮冠状动脉\n介入治疗后，可见……"


def test_hybrid() -> None:
    check("裸 substring 对折行确实失效（反向断言）",
          "经皮冠状动脉介入治疗" not in FOLDED, "")
    check("折行 token 经去空白回退后命中（known_fail 转 pass）",
          token_matches("经皮冠状动脉介入治疗", FOLDED), "")
    check("原样能命中的 token 行为不变",
          token_matches("经皮冠状动脉", FOLDED), "")
    check("英文不做去空白回退，避免 'edit' 命中 'record it'（反向防护）",
          not token_matches("edit", "record it looks fine"), "")
    check("英文整词仍能命中", token_matches("record", "record it looks fine"), "")
    check("全角空格也被视为折行",
          token_matches("肛门成形术", "经会阴肛门\u3000成形术"), "")
    check("纯中文 token 的空格变体命中",
          token_matches("介入治疗", FOLDED.replace("\n", " ")), "")
    check("空 token 不命中", not token_matches("", FOLDED), "")
    check("混排 token（CT平扫）纳入回退范围",
          is_cjk_ish("CT平扫") and token_matches("CT平扫", "术后 CT\n平扫未见异常"),
          f"is_cjk_ish={is_cjk_ish('CT平扫')}")
    check("compact 抹掉全部空白（含全角空格）", compact("a b　c\nd") == "abcd",
          compact("a b　c\nd"))


def main() -> None:
    test_rgba()
    test_hybrid()
    bad = [r for r in results if r[0] == FAIL]
    for status, name, detail in results:
        print(f"[{status}] {name}" + (f" — {detail}" if detail else ""))
    print(f"\n{len(results) - len(bad)}/{len(results)} 通过")
    if bad:
        sys.exit(1)


if __name__ == "__main__":
    main()
