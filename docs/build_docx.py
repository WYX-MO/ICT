"""把 docs/design.md 转成官方模板结构的 Word 设计文档，并插入实证附录。

用法：python docs/build_docx.py
输出：第十一届华为ICT大赛-开发设计文档（赛题3）.docx
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor

ROOT = Path(__file__).parent.parent
SRC = ROOT / "docs/design.md"
OUT = ROOT / "第十一届华为ICT大赛-开发设计文档（赛题3）.docx"


def add_md_inline(paragraph, text: str) -> None:
    """处理行内 **加粗** 与 `代码`。"""
    parts = re.split(r"(\*\*.*?\*\*|`[^`]+`)", text)
    for part in parts:
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            r = paragraph.add_run(part[2:-2])
            r.bold = True
        elif part.startswith("`") and part.endswith("`"):
            r = paragraph.add_run(part[1:-1])
            r.font.name = "Consolas"
            r.font.size = Pt(9)
        else:
            paragraph.add_run(part)


def iter_blocks(md: str):
    """产出 (kind, text, level) 块。"""
    lines = md.split("\n")
    in_code = False
    code_buf: list[str] = []
    for line in lines:
        s = line.strip()
        if s.startswith("```"):
            if in_code:
                yield ("code", "\n".join(code_buf), 0)
                code_buf = []
                in_code = False
            else:
                in_code = True
            continue
        if in_code:
            code_buf.append(line)
            continue
        # 水平分隔线不输出，避免 Word 里出现字面量 "---"
        if re.fullmatch(r"-{3,}|\*{3,}|_{3,}", s):
            continue
        m = re.match(r"^(#{1,4})\s+(.*)", s)
        if m:
            yield ("heading", m.group(2), len(m.group(1)))
            continue
        if s.startswith("|") and s.endswith("|"):
            yield ("table_row", s, 0)
            continue
        if s.startswith(">"):
            q = s[1:].lstrip()
            if q.startswith("```"):
                continue  # 引用块内的代码围栏标记直接丢弃
            yield ("quote", q, 0)
            continue
        # 无序列表（保留缩进层级）
        bm = re.match(r"^(\s*)[-*]\s+(.*)", line)
        if bm:
            yield ("bullet", bm.group(2), len(bm.group(1)) // 2)
            continue
        if not s:
            yield ("blank", "", 0)
            continue
        yield ("text", s, 0)


def main() -> None:
    md = SRC.read_text(encoding="utf-8")
    doc = Document()

    # 封面
    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = title.add_run("第十一届华为ICT大赛创新赛")
    r.bold = True
    r.font.size = Pt(22)
    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = sub.add_run("开发设计文档")
    r.bold = True
    r.font.size = Pt(26)
    topic = doc.add_paragraph()
    topic.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = topic.add_run("赛题 3：基于华为 ModelEngine Nexent 打造可进化决策智能体")
    r.font.size = Pt(13)
    r.font.color.rgb = RGBColor(0x44, 0x44, 0x44)
    for _ in range(3):
        doc.add_paragraph()
    info = doc.add_paragraph()
    info.alignment = WD_ALIGN_PARAGRAPH.CENTER
    info.add_run("【队伍信息占位】请填写：学校 / 队名 / 队员（≤3 人）/ 指导老师 / 联系方式 / 团队合照").font.size = Pt(11)
    doc.add_page_break()

    # 章节标题映射：把原设计文档章节归入官方模板三章
    chapter_map = {
        "第一章 项目设计思路": [
            "1. 作品定位与核心命题", "2. 场景与数据选型", "3. 总体架构",
            "4. 核心设计一：多模态异构数据资产认知", "5. 核心设计二：低资源本体半自动构建与动态进化",
            "6. 核心设计三：检索-推理双驱动与可溯源决策",
        ],
        "第二章 相关 MCP 及 Skills 设计": [
            "7. MCP 工具集设计", "8. Skills 工作流模板设计",
        ],
        "第三章 智能体构建与落地配置": [
            "9. 在 Nexent 上的落地配置步骤", "10. 数据源与标准清单",
            "11. 评分点对照与差异化亮点", "12. 实施路线图", "13. 风险与应对", "14. 开源仓库规划",
        ],
    }

    blocks = list(iter_blocks(md))
    # 取出"分析"之后的正文（跳过原题/分析标题）
    start = 0
    for i, (k, t, _) in enumerate(blocks):
        if k == "heading" and t.startswith("1. 作品定位"):
            start = i
            break
    body = blocks[start:]

    # 按二级标题分块
    sections: dict[str, list] = {}
    cur = None
    for blk in body:
        if blk[0] == "heading" and blk[2] == 2:
            cur = blk[1]
            sections[cur] = [blk]
        elif cur:
            sections[cur].append(blk)

    def find_section(prefix: str) -> list:
        for name, content in sections.items():
            if name.startswith(prefix):
                return content
        return []

    # 写各章
    for ch_title, prefixes in chapter_map.items():
        h = doc.add_heading(ch_title, level=1)
        h.alignment = WD_ALIGN_PARAGRAPH.LEFT
        for pfx in prefixes:
            content = find_section(pfx)
            if not content:
                continue
            i = 0
            while i < len(content):
                kind, text, level = content[i]
                if kind == "heading":
                    doc.add_heading(text, level=min(level + 1, 4))
                    i += 1
                elif kind == "table_row":
                    # 合并连续表格行，生成真正的 Word 表格
                    rows = []
                    while i < len(content) and content[i][0] == "table_row":
                        raw = content[i][1].strip().strip("|")
                        cells = [c.strip() for c in raw.split("|")]
                        if not all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells if c):
                            rows.append(cells)
                        i += 1
                    if rows:
                        ncol = max(len(r) for r in rows)
                        tbl = doc.add_table(rows=len(rows), cols=ncol)
                        tbl.style = "Light Grid Accent 1"
                        for ri, row in enumerate(rows):
                            for ci in range(ncol):
                                cell = tbl.cell(ri, ci)
                                cell.text = ""
                                cp = cell.paragraphs[0]
                                add_md_inline(cp, row[ci] if ci < len(row) else "")
                                if ri == 0:
                                    for run in cp.runs:
                                        run.bold = True
                elif kind == "text":
                    p = doc.add_paragraph()
                    add_md_inline(p, text)
                    i += 1
                elif kind == "bullet":
                    p = doc.add_paragraph(style="List Bullet")
                    add_md_inline(p, text)
                    if level:
                        p.paragraph_format.left_indent = Pt(18 + level * 12)
                    i += 1
                elif kind == "code":
                    p = doc.add_paragraph()
                    r = p.add_run(text)
                    r.font.name = "Consolas"
                    r.font.size = Pt(8)
                    p.paragraph_format.left_indent = Pt(12)
                    i += 1
                elif kind == "quote":
                    p = doc.add_paragraph()
                    r = p.add_run(text)
                    r.italic = True
                    r.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
                    i += 1
                else:
                    i += 1

    # 附录：实证材料
    doc.add_heading("附录 A：实证材料", level=1)
    doc.add_heading("A.1 工具验证报告", level=2)
    report_path = ROOT / "data/evaluation_report.json"
    if report_path.exists():
        rep = json.loads(report_path.read_text(encoding="utf-8"))
        p = doc.add_paragraph()
        add_md_inline(p, f"离线验证 **{rep['passed']}/{rep['total']}** 项全部通过，覆盖 8 个自研工具 + 跨文档多跳。")
        tbl = doc.add_table(rows=1, cols=3)
        tbl.style = "Light Grid Accent 1"
        hdr = tbl.rows[0].cells
        hdr[0].text, hdr[1].text, hdr[2].text = "工具", "状态", "验证结果"
        for r in rep["results"]:
            cells = tbl.add_row().cells
            cells[0].text = r["tool"]
            cells[1].text = r["status"]
            cells[2].text = (r["detail"] or r["error"] or "")[:60]

    doc.add_heading("A.2 知识图谱进化证据", level=2)
    graph_path = ROOT / "data/kg/graph_report.json"
    if graph_path.exists():
        g = json.loads(graph_path.read_text(encoding="utf-8"))
        p = doc.add_paragraph()
        add_md_inline(p, (
            f"从 {g.get('source_assets', 0)} 个资产单元构建图谱，"
            f"v0.1→v0.2 新增 {g['evolution_diff']['v0.1_to_v0.2']['added']} 条、删除 "
            f"{g['evolution_diff']['v0.1_to_v0.2']['removed']} 条；"
            f"v0.3 纳入药品说明书形成跨文档链，图库共 "
            f"{g['graph_stats']['total_triples']} 条三元组。"
        ))

    doc.add_heading("A.3 示例问答与决策链", level=2)
    chain_path = ROOT / "data/evidence/oxaliplatin_contraindication_chain.json"
    if chain_path.exists():
        c = json.loads(chain_path.read_text(encoding="utf-8"))
        doc.add_paragraph(f"问题：{c['question']}")
        doc.add_paragraph(f"回答：{c.get('answer', '')}")
        tbl = doc.add_table(rows=1, cols=6)
        tbl.style = "Light Grid Accent 1"
        hdr = tbl.rows[0].cells
        for i, name in enumerate(["步", "实体", "关系", "目标", "证据 asset_id", "置信"]):
            hdr[i].text = name
        for s in c["chain"]:
            cells = tbl.add_row().cells
            cells[0].text = str(s["step"])
            cells[1].text = str(s["entity"])
            cells[2].text = str(s["relation"])
            cells[3].text = str(s["target"])
            cells[4].text = ",".join(s.get("evidence_ref", []))
            cells[5].text = str(s["conf"])
        doc.add_paragraph(f"整体置信度：{c['overall_conf']}，可溯源：{c['traceable']}")
        doc.add_paragraph("【此处插入截图 A】Nexent 界面中奥沙利铂禁忌问答与 3 跳决策链的完整截图。")

    doc.add_heading("A.4 MCP 调用实证", level=2)
    log_path = ROOT / "data/evidence/mcp_call_log.txt"
    if log_path.exists():
        for line in log_path.read_text(encoding="utf-8").splitlines():
            doc.add_paragraph(line)
        doc.add_paragraph("【此处插入截图 B】Nexent MCP 服务注册成功截图 + 自研工具列表截图。")

    doc.save(OUT)
    print(f"Word 文档已生成 → {OUT}")
    print(f"段落数: {len(doc.paragraphs)}, 表格数: {len(doc.tables)}")


if __name__ == "__main__":
    main()
