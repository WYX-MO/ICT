"""检测 PDF 中真实嵌入图片（供「临床路径/指南是否含图」的风险评估使用）。

零第三方依赖：直接解析 PDF 字节流，统计 /Subtype /Image XObject，
并对 FlateDecode 压缩的对象流（PDF 1.5+ 常用）解压后再扫一遍，
避免「对象被压缩→漏报」的问题。

用法:
  python3 evaluation/detect_pdf_images.py <file1.pdf> [file2.pdf ...]

输出每份 PDF 的:
  raw    = 未压缩流中出现的图片 XObject 数
  objstm = 压缩对象流中出现的图片 XObject 数（PDF1.5 对象流场景）
  mask   = /ImageMask 计数（文字渲染位图，通常非"内容图片"）
  media  = 图片字节总量估计（DCT/JPX/Flate 等图像流的 stream 长度和）
  verdict = EMPTY / TEXT_ONLY / HAS_IMAGES
"""
from __future__ import annotations

import re
import sys
import zlib

IMG_RE = re.compile(rb"/Subtype\s*/Image\b")
MASK_RE = re.compile(rb"/ImageMask\s*(?:true|\btrue\b)")
STREAM_RE = re.compile(rb"stream\r?\n?(.*?)endstream", re.S)
# 对象流标记 /Type/ObjStm（这些流要解压后再扫）
OBJSTM_RE = re.compile(rb"/Type\s*/ObjStm\b")


def _scan(data: bytes) -> tuple[int, int, int]:
    """返回 (image_xobject数, mask数) — 在给定字节段上。"""
    return len(IMG_RE.findall(data)), len(MASK_RE.findall(data))


def detect(path: str) -> dict:
    raw = open(path, "rb").read()
    n_img, n_mask = _scan(raw)
    objstm_img = 0
    media_bytes = 0
    for m in STREAM_RE.finditer(raw):
        body = m.group(1)
        # 压缩流先尝试解压（对象流/内容流）
        try:
            dec = zlib.decompress(body)
            if OBJSTM_RE.search(raw[max(0, m.start() - 600):m.start() + 80]):
                objstm_img += _scan(dec)[0]
            else:
                # 普通内容流里也可能藏图像 XObject 声明
                objstm_img += _scan(dec)[0]
        except zlib.error:
            pass
        # 图像流字节量估计：含 Filter=/Image 的未压缩流（DCT/JPX）
        header = raw[max(0, m.start() - 600):m.start()]
        if IMG_RE.search(header) and b"/Filter" in header:
            media_bytes += len(body)
    total = n_img + objstm_img
    verdict = "HAS_IMAGES" if total - n_mask > 0 else ("TEXT_ONLY" if len(raw) > 1000 else "EMPTY")
    return {
        "file": path.split("/")[-1],
        "raw": n_img,
        "objstm": objstm_img,
        "mask": n_mask,
        "media_bytes_est": media_bytes,
        "size_kb": round(len(raw) / 1024, 1),
        "verdict": verdict,
    }


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    for p in argv:
        try:
            r = detect(p)
        except Exception as e:  # noqa: BLE001
            print(f"ERROR {p}: {e}")
            continue
        print(f"{r['verdict']:>10} | imgs={r['raw']}+{r['objstm']} mask={r['mask']} "
              f"| media≈{r['media_bytes_est']/1024:.0f}KB | {r['size_kb']}KB | {r['file'][:60]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
