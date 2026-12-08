"""构造「图文」测试样本（**合成数据，非真实病历/指南**）。

用途：现有语料（55 docx + 11 PDF）实测零图片，无法覆盖赛题要求的「图文」模态。
本脚本渲染两张中文医学图（流程图 / 说明书页），分别嵌入 docx 与 PDF，作为
OCR 链路的**合成**测试样本；文件名与内容均带「合成」标注，避免冒充真实数据。

产物（data/raw/multimodal/synthetic/）：
  SYNTH_合成_STEMI急诊再灌注决策流程图.docx   正文 + 内嵌流程图（JPEG，含轻微噪声）
  SYNTH_合成_注射用奥沙利铂说明书扫描件.pdf   两页整页图像，无文字层（模拟扫描件）
  SYNTH_ground_truth.json                     每张图的逐行文字真值，用于 OCR 准确率核算

依赖：pillow（项目 OCR venv 已安装）
用法：python evaluation/build_synthetic_multimodal_samples.py
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data/raw/multimodal/synthetic"
FONT_PATH = "/System/Library/Fonts/Hiragino Sans GB.ttc"
FONT_BOLD = "/System/Library/Fonts/STHeiti Medium.ttc"
W, H = 1600, 1150


def _font(size: int, bold: bool = False):
    return ImageFont.truetype(FONT_BOLD if bold else FONT_PATH, size)


def _box(d: ImageDraw.ImageDraw, xy, text: str, size=30, bold=False, fill="#FFFFFF",
         outline="#333333", width=3, pad=18) -> None:
    """画圆角矩形并在其中居中排版（支持 \n 换行）。"""
    f = _font(size, bold)
    lines = text.split("\n")
    line_h = size + 10
    tw = max(d.textlength(l, font=f) for l in lines)
    th = line_h * len(lines)
    w = max(tw + 2 * pad, 60)
    h = th + 2 * pad
    x, y = xy
    d.rounded_rectangle([x, y, x + w, y + h], radius=10, fill=fill, outline=outline, width=width)
    cy = y + pad
    for l in lines:
        lw = d.textlength(l, font=f)
        d.text((x + (w - lw) / 2, cy), l, font=f, fill="#111111")
        cy += line_h
    return w, h


def _arrow(d: ImageDraw.ImageDraw, p1, p2, width=6, color="#444444") -> None:
    d.line([p1, p2], fill=color, width=width)
    # 简易箭头头部
    import math

    ang = math.atan2(p2[1] - p1[1], p2[0] - p1[0])
    L, spread = 22, math.pi / 7
    for s in (-spread, spread):
        d.line([p2, (p2[0] - L * math.cos(ang + s), p2[1] - L * math.sin(ang + s))],
               fill=color, width=width)


def _degrade(img: Image.Image, seed: int) -> Image.Image:
    """轻微高斯噪声 + JPEG 压缩，模拟扫描/拍照劣化（仍属合成，非真实扫描件）。"""
    rnd = random.Random(seed)
    px = img.load()
    for _ in range(int(img.width * img.height * 0.02)):
        x, y = rnd.randrange(img.width), rnd.randrange(img.height)
        r, g, b = px[x, y]
        k = rnd.randint(-18, 18)
        px[x, y] = (max(0, min(255, r + k)), max(0, min(255, g + k)), max(0, min(255, b + k)))
    return img


STEMI_LINES = [
    "急性ST段抬高型心肌梗死急诊再灌注决策流程",
    "（合成样本）",
    "疑似STEMI患者到院",
    "胸痛持续时间≤12小时",
    "10分钟内完成12导联心电图",
    "ST段抬高≥2个相邻导联？",
    "否：按非ST段抬高型ACS流程处理",
    "是：启动再灌注治疗评估",
    "预计120分钟内可完成直接PCI？",
    "能：首选直接PCI",
    "不能：无禁忌证者30分钟内静脉溶栓",
    "溶栓成功？",
    "是：2至24小时内转运行冠状动脉造影",
    "否：立即行补救性PCI",
    "术后双联抗血小板治疗至少12个月",
]


def draw_stemi_flowchart() -> Image.Image:
    img = Image.new("RGB", (W, H), "#FAFAF7")
    d = ImageDraw.Draw(img)
    title_f = _font(38, True)
    tw = d.textlength(STEMI_LINES[0], font=title_f)
    d.text(((W - tw) / 2, 26), STEMI_LINES[0], font=title_f, fill="#111111")
    sub_f = _font(24)
    sw = d.textlength(STEMI_LINES[1], font=sub_f)
    d.text(((W - sw) / 2, 78), STEMI_LINES[1], font=sub_f, fill="#8A5A00")

    _box(d, (600, 120), stemi_lines_box(2, 3), size=28)
    _arrow(d, (800, 236), (800, 256))
    _box(d, (600, 252), STEMI_LINES[4], size=28)
    _arrow(d, (800, 330), (800, 358))
    _box(d, (600, 362), STEMI_LINES[5], size=28, fill="#EAF2FF")
    # 左右分支
    _arrow(d, (600, 440), (330, 470))
    _box(d, (60, 472), STEMI_LINES[6], size=26, fill="#FFF4E5")
    _arrow(d, (800, 440), (800, 468))
    _box(d, (600, 472), STEMI_LINES[7], size=27, fill="#E8F7EC")
    _arrow(d, (800, 548), (800, 580))
    _box(d, (600, 584), STEMI_LINES[8], size=27, fill="#EAF2FF")
    _arrow(d, (600, 650), (330, 690))
    _box(d, (120, 694), STEMI_LINES[9], size=27, fill="#E8F7EC")
    _arrow(d, (930, 650), (1180, 690))
    _box(d, (1075, 694), STEMI_LINES[10], size=25, fill="#FFF4E5")
    _arrow(d, (1180, 776), (1180, 812))
    _box(d, (1075, 814), STEMI_LINES[11], size=26, fill="#EAF2FF")
    _arrow(d, (1075, 876), (820, 918))
    _box(d, (450, 922), STEMI_LINES[12], size=24, fill="#E8F7EC")
    _arrow(d, (1225, 876), (1300, 918))
    _box(d, (1290, 920), STEMI_LINES[13], size=24, fill="#FFECEC")
    _box(d, (250, 1030), STEMI_LINES[14], size=25, fill="#F1F1F1")
    return _degrade(img, seed=11).resize((1400, int(1400 * H / W)), Image.LANCZOS)


def stemi_lines_box(a: int, b: int) -> str:
    return STEMI_LINES[a] + "\n" + STEMI_LINES[b]


DRUG_TITLE = "注射用奥沙利铂说明书（合成样本）"
DRUG_SECTIONS = [
    ("【药品名称】", "通用名称：注射用奥沙利铂\n商品名称：（合成样本，无对应商品）"),
    ("【成份】", "主要成份为奥沙利铂，辅料为乳糖。"),
    ("【适应症】", "与5-氟尿嘧啶和亚叶酸钙联合用于转移性结直肠癌的一线治疗。\n用于原发肿瘤完全切除后Ⅲ期结肠癌的辅助治疗。"),
    ("【用法用量】", "推荐剂量为85mg/m2，静脉滴注2至6小时，每2周重复一次。\n与5-氟尿嘧啶联合用药时，应先给予奥沙利铂。\n轻中度肾功能不全者无需调整剂量。"),
    ("【禁忌】", "1.对铂类化合物有过敏史者禁用。\n2.严重肾功能不全（肌酐清除率<30ml/min）者禁用。\n3.伴有周围感觉神经病变者禁用。\n4.妊娠期及哺乳期妇女禁用。"),
    ("【不良反应】", "常见外周感觉神经病变、恶心、呕吐、腹泻、中性粒细胞减少。\n偶见过敏反应、肝功能异常。"),
    ("【注意事项】", "用药期间应监测血常规及肝肾功能。\n出现持续性感觉异常时应考虑减量或停药。\n禁止用生理盐水稀释或与其他药物同瓶滴注。"),
    ("【贮藏】", "遮光，密闭，在25℃以下保存。"),
]


def draw_drug_label_page(page_no: int) -> Image.Image:
    img = Image.new("RGB", (1240, 1754), "#FFFFFF")  # A4 @150dpi
    d = ImageDraw.Draw(img)
    f_title = _font(34, True)
    f_head = _font(26, True)
    f_body = _font(23)
    y = 70
    if page_no == 1:
        tw = d.textlength(DRUG_TITLE, font=f_title)
        d.text(((1240 - tw) / 2, y), DRUG_TITLE, font=f_title, fill="#111111")
        y += 66
        note = "本页为合成测试样本，内容用于 OCR 链路验证"
        nw = d.textlength(note, font=_font(20))
        d.text(((1240 - nw) / 2, y), note, font=_font(20), fill="#8A5A00")
        y += 56
        for head, body in DRUG_SECTIONS[:4]:
            d.text((80, y), head, font=f_head, fill="#0B3D6B")
            y += 40
            for line in body.split("\n"):
                d.text((100, y), line, font=f_body, fill="#111111")
                y += 34
            y += 18
    else:
        d.text((80, y), "【禁忌】（续）", font=f_head, fill="#0B3D6B")
        y += 60
        for head, body in DRUG_SECTIONS[4:]:
            d.text((80, y), head, font=f_head, fill="#0B3D6B")
            y += 40
            for line in body.split("\n"):
                d.text((100, y), line, font=f_body, fill="#111111")
                y += 34
            y += 18
        y += 30
        d.rectangle([70, y, 1170, y + 120], outline="#999999", width=2)
        d.text((100, y + 20), "生产企业：（合成样本，无对应企业）", font=f_body, fill="#111111")
        d.text((100, y + 60), "核准日期：2026年12月（合成）", font=f_body, fill="#111111")
    d.text((80, 1680), f"第 {page_no} 页 共 2 页", font=_font(20), fill="#666666")
    return _degrade(img, seed=100 + page_no)


def build_docx(image_path: Path, out_path: Path) -> None:
    from docx import Document
    from docx.shared import Cm

    doc = Document()
    doc.add_heading("急性ST段抬高型心肌梗死急诊再灌注流程（合成样本）", level=1)
    doc.add_paragraph(
        "说明：本文件为 OCR/图文链路测试而合成，正文与配图均由脚本生成，"
        "不对应任何真实病历、指南原件或患者数据。"
    )
    doc.add_paragraph("一、适用范围")
    doc.add_paragraph(
        "适用于发病12小时以内、具备典型缺血性胸痛表现且心电图提示ST段抬高的患者，"
        "用于演示急诊再灌注决策路径的图文资产抽取。"
    )
    doc.add_paragraph("二、关键时间节点")
    doc.add_paragraph(
        "首次医疗接触到心电图完成时间不超过10分钟；确诊后至导丝通过时间不超过90分钟；"
        "无条件行直接PCI且无溶栓禁忌者，应在30分钟内启动静脉溶栓。"
    )
    doc.add_paragraph("三、流程图")
    doc.add_picture(str(image_path), width=Cm(15.5))
    doc.add_paragraph("图1 急性ST段抬高型心肌梗死急诊再灌注决策流程（合成）")
    doc.add_paragraph("四、术后管理")
    doc.add_paragraph(
        "术后双联抗血小板治疗至少12个月，并评估左心室射血分数与心脏康复计划。"
    )
    doc.save(str(out_path))


def build_pdf(pages: list[Image.Image], out_path: Path) -> None:
    pages[0].save(str(out_path), "PDF", resolution=150.0, save_all=True,
                  append_images=pages[1:])


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    stemi = draw_stemi_flowchart()
    stemi_path = OUT / "SYNTH_合成_STEMI流程图.png"
    stemi.save(stemi_path, "PNG")
    docx_path = OUT / "SYNTH_合成_STEMI急诊再灌注决策流程图.docx"
    build_docx(stemi_path, docx_path)

    pdf_path = OUT / "SYNTH_合成_注射用奥沙利铂说明书扫描件.pdf"
    build_pdf([draw_drug_label_page(1), draw_drug_label_page(2)], pdf_path)

    gt = {
        "_note": "合成样本真值：用于 OCR 字符准确率核算，不代表真实文档排版",
        "SYNTH_合成_STEMI急诊再灌注决策流程图.docx": {
            "asset_hint": "内嵌图片#1",
            "lines": STEMI_LINES,
        },
        "SYNTH_合成_注射用奥沙利铂说明书扫描件.pdf": {
            "asset_hint": "第1-2页",
            "lines": [DRUG_TITLE]
            + ["本页为合成测试样本，内容用于 OCR 链路验证"]
            + [h for h, _ in DRUG_SECTIONS]
            + [ln for _, b in DRUG_SECTIONS for ln in b.split("\n")]
            + ["第 1 页 共 2 页", "第 2 页 共 2 页",
               "生产企业：（合成样本，无对应企业）",
               "核准日期：2026年12月（合成）"],
        },
    }
    (OUT / "SYNTH_ground_truth.json").write_text(
        json.dumps(gt, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已生成 → {docx_path}")
    print(f"已生成 → {pdf_path}")
    print(f"已生成 → {OUT / 'SYNTH_ground_truth.json'}")


if __name__ == "__main__":
    main()
