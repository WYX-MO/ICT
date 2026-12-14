"""把 docs/design.md 渲染成**官方模板骨架**的 Word 设计文档。

为什么重写（对应 `docs/scoring_analysis.md` 的 F1/F2）：官方模板
`【赛题3-模板1】创新赛-开发设计文档-…（初赛阶段）.docx` 的骨架只有三章——

    第一章 项目设计思路
        ├ 智能体设计背景、应用场景、数据来源（必填）
        ├ agent设计（必填）
        ├ 相关MCP及Skills设计（必填）
        └ 其他补充（如有）
    第二章 代码说明（完整代码文件请作为单独附件（必选），与本文档一并打包上传）
    第三章 参考资料（如有）

而旧版脚本把设计文档切成了「第一章 / 第二章 相关 MCP 及 Skills 设计 / 第三章 智能体构建与
落地配置」——章名与模板不符、必填的四个二级标题一个都没有，评委按模板对号入座时直接找不着。
模板的封面表（队伍基础信息 8 行 + 作品简介 5 行，含 1 张 2M 合照）此前也只有一句段落占位。

本版做法：**内容一律不动，只改归置**。`design.md` 的每个二级章节被显式映射到四个必填
二级标题之一；映射表漏掉的章节会自动落入「其他补充」并打印告警，所以不可能悄悄丢内容。

用法：python3 docs/build_docx.py
输出：第十一届华为ICT大赛-开发设计文档（赛题3）.docx
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path

from datetime import datetime, timezone

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor, Inches, Cm

ROOT = Path(__file__).parent.parent
SRC = ROOT / "docs/design.md"
OUT = ROOT / "第十一届华为ICT大赛-开发设计文档（赛题3）.docx"
SOURCES = [ROOT / "data/SOURCES.md",
           ROOT / "data/raw/multimodal/SOURCES.md",
           ROOT / "data/raw/multimodal/real_zh/SOURCES_zh.md"]

# 本机绝对路径不进交付物（scoring_analysis F4）
LOCAL_PATH_RE = re.compile(r"(/(?:mnt|home|Users)/[^\s`，。）)]+)")

# ---------- 官方模板骨架 ----------
# (模板要求的二级标题, [归入该节的 design.md 二级章节前缀])
CHAPTER1_H2 = [
    ("智能体设计背景、应用场景、数据来源（必填）",
     ["赛题 3", "赛题背景", "任务要求", "1. 作品定位", "2. 场景与数据选型",
      "10. 数据源与标准清单"]),
    ("agent设计（必填）",
     ["3. 总体架构", "4. 核心设计一", "5. 核心设计二", "6. 核心设计三",
      "9. 在 Nexent 上的落地配置步骤", "12. 实施路线图", "13. 风险与应对"]),
    ("相关MCP及Skills设计（必填）",
     ["7. MCP 工具集设计", "8. Skills 工作流模板设计"]),
    ("其他补充（如有）",
     ["11. 评分点对照", "14. 开源仓库规划"]),
]
# design.md 里归第三章的内容（不是章节号，是标题前缀）
CHAPTER3_PREFIXES = ["开发资料", "分享要求"]

# 第二章用的人工清单：design.md 里没有对应的章节，必须在这里写明（保持与仓库实际一致）
CODE_INVENTORY: list[tuple[str, str, str]] = [
    ("智能体与服务编排", "mcp_server/server.py",
     "FastMCP + SSE，11 个工具（8 自研 + 2 辅助 + 1 ALOR 集成）；`hybrid_search` 的匹配规则已下沉到 text_match"),
    ("结构化资产认知", "mcp_server/med_asset.py",
     "文本/表格 docx → 统一资产 Schema（含 provenance 与 standard_ref）"),
    ("图文资产认知", "mcp_server/image_asset.py",
     "docx 内嵌图/PDF 页 → RapidOCR → image/mixed/page 资产；`to_rgb_array()` 先按 alpha 合成白底（修复透明区变黑致 OCR 归零）"),
    ("本体与图库", "mcp_server/ontology.py",
     "种子本体（domain/range）、三元组版本化 upsert、多跳查询、v0.1→v0.4 进化记录"),
    ("标准编码值校验", "mcp_server/std_codebook.py",
     "纯 stdlib 解析 xlsx：ICD-10 国临版 2.0（35,862）+ ICD-9-CM-3 国临版 3.0（13,688）；双向前缀匹配、`SYSTEM:a/b/c` 逐段判定"),
    ("审核优先级排序 ALOR", "mcp_server/active_learning_review.py",
     "`score = α·U + β·C + γ·S`，现行默认 (0.5,0,0.5) + 值校验、C 关闭；tail_rarity/degree/novelty 保留为对照开关"),
    ("标签→权重再估", "mcp_server/review_feedback.py",
     "闭环的读取侧：单纯形网格搜索 + 样本量守卫；定位为离线诊断（真实标签上再估选中已被反例证伪的 tail_rarity）"),
    ("无依赖匹配规则", "mcp_server/text_match.py",
     "`compact` / `is_cjk_ish` / `token_matches`：中文 token 的去空白回退，修 OCR 折行导致的检索失败"),
    ("Skill 模板", "skills/*",
     "可迁移的工作流模板（含 decision-audit 等）"),
    ("合成评测", "evaluation/eval_active_learning.py",
     "注入式错误 10 轮 × 20 错误，含消融、体系级定向验证（system_probes）；输出 evaluation/active_learning_report.json"),
    ("真实抽取错误评测", "evaluation/eval_real_errors_cmeie.py",
     "外部 CMeIE 714 条真实对错样本；AUROC + Top-5/10/20/30% 阶梯 + 子类召回 + 高危加权 + 逐档 head-to-head"),
    ("成本-收益换算", "evaluation/cost_benefit_model.py",
     "队列→工时（全量/仅Top-K/分层三策略），6 条审计 invalid 名次核对与循环性声明、漏检敏感性"),
    ("反馈闭环 A/B", "evaluation/eval_feedback_loop.py",
     "生产库/合成/真实三段验证闭环能否跑通与是否有增益"),
    ("真实图谱审计", "evaluation/audit_std_codes.py",
     "对已入库边做全量码值判定（非合成），输出 data/standards_audit.json"),
    ("图文链路验证", "evaluation/verify_image_pipeline.py / verify_image_pipeline_zh.py",
     "英文/中文真实图文样本的 OCR 准确率双口径 + 检索断言（含 known_fail 的缺陷记录方式）"),
    ("主链路修复单测", "evaluation/test_main_chain_fixes.py",
     "18 项离线断言（不需 OCR/网络/mcp），含「旧行为确实失效」的反向断言"),
    ("数据获取与许可", "data/fetch_data.py, data/SOURCES.md, evaluation/external/",
     "来源 URL + SHA256 + 许可逐项核实；含原文的派生数据不入库（CC BY-NC-SA / 第三方版权）"),
]

REPRODUCE_CMDS = [
    "python3 evaluation/test_main_chain_fixes.py                      # 离线单测，无外部依赖",
    "PYTHONHASHSEED=0 python3 evaluation/eval_active_learning.py      # 合成注入主评测",
    "PYTHONHASHSEED=0 python3 evaluation/eval_real_errors_cmeie.py    # CMeIE 真实错误排序（需本地派生样本）",
    "PYTHONHASHSEED=0 python3 evaluation/cost_benefit_model.py        # 队列→工时换算",
    "PYTHONHASHSEED=0 python3 evaluation/eval_feedback_loop.py        # 反馈闭环三段验证",
    "python3 evaluation/audit_std_codes.py --only-current             # 真实图谱全量码值自查",
    "python3 mcp_server/server.py                                     # MCP 服务（SSE）",
]


def add_md_inline(paragraph, text: str) -> None:
    """处理行内 **加粗** 与 `代码`。**每个分支都要过 sanitize**——
    绝对路径最常出现在反引号里，只洗普通文本等于没洗。"""
    parts = re.split(r"(\*\*.*?\*\*|`[^`]+`)", text)
    for part in parts:
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            r = paragraph.add_run(sanitize(part[2:-2]))
            r.bold = True
        elif part.startswith("`") and part.endswith("`"):
            r = paragraph.add_run(sanitize(part[1:-1]))
            r.font.name = "Consolas"
            r.font.size = Pt(9)
        else:
            paragraph.add_run(sanitize(part))


def sanitize(text: str) -> str:
    """抹掉本机绝对路径——文档要随附件包发出去，路径里带用户名。"""
    return LOCAL_PATH_RE.sub("<本地数据目录>", text)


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


def render_blocks(doc: Document, blocks: list[tuple], base_level: int = 3) -> None:
    """把一段 design.md 块写进 doc。

    `base_level`：design.md 的 H2 在模板里落到第几级标题。模板第一章下的必填项是 H2，
    所以 design.md 的章节标题（H2）在这里降为 H3、小节（H3）降为 H4，最深封在 H5。
    """
    i = 0
    while i < len(blocks):
        kind, text, level = blocks[i]
        if kind == "heading":
            # 原 H2 → base_level，原 H3/H4 依次顺移，超过 5 级的一律用 5
            doc.add_heading(text, level=min(base_level + max(level - 2, 0), 5))
            i += 1
        elif kind == "table_row":
            rows: list[list[str]] = []
            while i < len(blocks) and blocks[i][0] == "table_row":
                raw = blocks[i][1].strip().strip("|")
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
            r = p.add_run(sanitize(text))
            r.font.name = "Consolas"
            r.font.size = Pt(8)
            p.paragraph_format.left_indent = Pt(12)
            i += 1
        elif kind == "quote":
            p = doc.add_paragraph()
            r = p.add_run(sanitize(text))
            r.italic = True
            r.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
            i += 1
        else:
            i += 1


def split_sections(blocks: list[tuple]) -> dict[str, list[tuple]]:
    """按 design.md 的 H2 切成 {标题: 块列表}，H1（如「分析」）之上的段落归入 (前言)。"""
    sections: dict[str, list[tuple]] = {"(前言)": []}
    cur = "(前言)"
    for blk in blocks:
        if blk[0] == "heading" and blk[2] == 1:
            continue                      # 「原题」「分析」这类 H1 只是分组，不进正文
        if blk[0] == "heading" and blk[2] == 2:
            cur = blk[1]
            sections[cur] = [blk]
            continue
        sections[cur].append(blk)
    return sections


def take(sections: dict, prefixes: list[str],
         sink: list[str] | None = None) -> list[tuple]:
    """按前缀取章节，取走的从字典里移除（便于最后检查有没有漏）。"""
    out: list[tuple] = []
    for name in list(sections):
        if any(name.startswith(p) for p in prefixes):
            if sink is not None:
                sink.append(name)
            out += sections.pop(name)
    return out


def _row(table, label: str, value: str, label_span: int = 1) -> None:
    """往队伍信息表里写一行（col0=标签，col1..4 合并为值区）。"""
    cells = table.add_row().cells
    cells[0].text = label
    for run in cells[0].paragraphs[0].runs:
        run.bold = True
    merged = cells[1]
    for c in cells[2:]:
        merged = merged.merge(c)
    merged.text = value


def build_cover_and_team(doc: Document) -> None:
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
    doc.add_paragraph()

    # ---- 参赛队伍基础信息（结构与官方模板逐行对齐；留白处由队员填写）----
    t = doc.add_table(rows=1, cols=5)
    t.style = "Table Grid"
    head = t.rows[0].cells[0]
    for c in t.rows[0].cells[1:]:
        head = head.merge(c)
    head.text = "参赛队伍基础信息"
    for run in head.paragraphs[0].runs:
        run.bold = True
    _row(t, "学校名称", "华中科技大学")
    _row(t, "队伍名称", "焦糖拿铁")
    # 队伍成员两行：第一行是列头（指导老师 / 队员×3），第二行留白填写
    mm = t.add_row().cells
    mm[0].text = "队伍成员"
    for run in mm[0].paragraphs[0].runs:
        run.bold = True
    mm[1].text = "指导老师（1人）"
    member_head = mm[2]
    for c in mm[3:]:
        member_head = member_head.merge(c)
    member_head.text = "队员姓名（不超过3人）"
    nm = t.add_row().cells
    nm[0].text = ""
    nm[1].text = "游闯闯"
    nm[2].text = "王逸轩（队长）"
    nm[3].text = "卢泳希"
    nm[4].text = "冯阳煜"
    _row(t, "队长联系电话", "15243839838")
    _row(t, "队长联系邮箱", "1739645729@qq.com")
    _row(t, "团队合照", "【待插入：1 张 2M 左右的团队合照（模板硬性要求，缺失即视为交付物不全）】")
    _row(t, "团队分工", "王逸轩（队长）：整体方案设计与算法主线——ALOR 审核优先级排序、国标码表对齐、"
                        "评测脚本与结果分析；负责 GitHub 仓库与提交物口径统一。"
                        "卢泳希：数据与知识库建设——224 份临床路径批量解析、药品说明书/多模态资产整理入库、"
                        "Nexent 云端环境部署与 MCP 服务运维（systemd + SSE 接入）。"
                        "冯阳煜：平台与文档——Nexent 智能体配置与 Skills 工作流搭建、示例问答实测与截图取证、"
                        "开发设计文档撰写与格式校对。三人共同负责人在回路试点审核与交叉检查。")

    doc.add_paragraph()
    # ---- 参赛作品简介（同样来自模板首表）----
    t2 = doc.add_table(rows=1, cols=5)
    t2.style = "Table Grid"
    head = t2.rows[0].cells[0]
    for c in t2.rows[0].cells[1:]:
        head = head.merge(c)
    head.text = "参赛作品简介"
    for run in head.paragraphs[0].runs:
        run.bold = True
    _row(t2, "赛题", "赛题 3：基于华为 ModelEngine Nexent 打造可进化决策智能体")
    _row(t2, "摘要", "面向国家卫健委临床路径这类低资源医疗存量文档，构建"
                     "「多模态资产认知 + 半自动本体进化 + 检索-推理双驱动溯源」的决策智能体。"
                     "本体侧以 ALOR 审核优先级排序压缩人工审核量（344 条边全量逐条约 17.2 小时，"
                     "分层处置约 2.56 小时，省 85.1%），并用外接国标码表把「编码是否存在」变成可判定事实；40 条人在回路试点实测高危队列 12.4× 错误富集；"
                     "评测同时给出合成设定与外部真实抽取错误两组数字，不互相背书。"
                     "【500 字以内，可按最终口径微调】")
    _row(t2, "应用技术", "Nexent / FastMCP(SSE) / RAG 混合检索 / 本体与 ICD-10·ICD-9-CM-3 标准对齐 / "
                         "弱监督抽取 + ALOR 排序 / RapidOCR 图文链路 / Skills 工作流模板")
    _row(t2, "智能体展示", "下页起依次为：Agent 配置页（模型/工具/知识库/提示词）、Nexent MCP 注册与 11 工具列表、"
                          "本地奥沙利铂禁忌 3 跳决策链、跨文档多跳路径（临床路径→药品说明书禁忌）、"
                          "本体版本 v0.3→v0.4 diff 与图库统计 344 条边（云端端到端实测）。")

    # ---- 智能体展示截图（docs/screenshots/，2026-12-14 终版）----
    _shots = [
        ("F_agent_config.png", "截图 1 · Agent 配置页：模型 / 工具 / 知识库 / 提示词装配"),
        ("mcp_tools_11_11.png", "截图 2 · MCP 服务注册与 11 个自研工具列表（含 ALOR 排序 review_ontology_candidates）"),
        ("B_decision_chain.png", "截图 3 · 奥沙利铂禁忌问答：3 跳决策链与证据溯源"),
        ("C_multi_hop.png", "截图 4 · 跨文档多跳：临床路径用药 → 药品说明书禁忌/类别"),
        ("D_version_diff.png", "截图 5 · 本体版本 diff（v0.3→v0.4 新增 274 条、无删除、累积式进化）与图库统计（344 条边）"),
    ]
    doc.add_heading("智能体展示（截图）", level=2)
    for fn, cap in _shots:
        p = doc.add_paragraph()
        p.alignment = 1  # 居中
        p.add_run().add_picture(str(ROOT / "docs/screenshots" / fn), width=Inches(5.6))
        cp_ = doc.add_paragraph(cap)
        cp_.alignment = 1
        for r in cp_.runs:
            r.font.size = Pt(9)
    doc.add_page_break()


def build_code_chapter(doc: Document) -> None:
    doc.add_heading(
        "第二章 代码说明（完整代码文件请作为单独附件（必选），与本文档一并打包上传）", level=1)
    p = doc.add_paragraph()
    add_md_inline(p,
        "完整代码随本文档一并打包（`提交包.zip`，由 `docs/build_submission.py` 生成，"
        "内含 sha256 清单；已剔除 `__pycache__`、`*.db.bak`、本地绝对路径与密钥占位，"
        "并按许可排除 CMeIE 派生样本与第三方 PDF 原件）。本章只说明**模块职责与复现方式**，"
        "不粘贴整段源码，避免与附件不一致。")

    doc.add_heading("2.1 模块清单", level=2)
    tbl = doc.add_table(rows=1, cols=3)
    tbl.style = "Light Grid Accent 1"
    for i, name in enumerate(["分层", "文件", "职责与关键实现点"]):
        tbl.rows[0].cells[i].text = name
        for run in tbl.rows[0].cells[i].paragraphs[0].runs:
            run.bold = True
    for layer, files, desc in CODE_INVENTORY:
        cells = tbl.add_row().cells
        cells[0].text = layer
        p = cells[1].paragraphs[0]
        r = p.add_run(files)
        r.font.name = "Consolas"
        r.font.size = Pt(8.5)
        add_md_inline(cells[2].paragraphs[0], desc)

    doc.add_heading("2.2 一键复现", level=2)
    for cmd in REPRODUCE_CMDS:
        p = doc.add_paragraph()
        r = p.add_run(sanitize(cmd))
        r.font.name = "Consolas"
        r.font.size = Pt(8.5)
        p.paragraph_format.left_indent = Pt(12)
    q = doc.add_paragraph()
    r = q.add_run("评测脚本统一固定 `PYTHONHASHSEED=0`，同一台机器上可逐位复现；"
                  "涉及外部数据集的脚本在文件缺失时会直接报错退出并提示获取方式，不静默产出空指标。")
    r.italic = True
    r.font.color.rgb = RGBColor(0x66, 0x66, 0x66)

    doc.add_heading("2.3 关键算法（公式级说明）", level=2)
    add_md_inline(doc.add_paragraph(),
        "- ALOR：`score = α·U + β·C + γ·S`，现行默认 `α=0.5, β=0, γ=0.5`、"
        "`centrality_mode=none`、`code_validation=True`；"
        "`U = (1-conf) + 0.2·[标准锚点缺失] + 0.15·(1-min(support,5)/5)`，"
        "`S` 含 domain/range 违反（1.0）、体系错位（0.8）、同体系多码（0.7）、"
        "**值不在国标码表**（`VALUE_NOT_IN_STD=0.9`）。")
    add_md_inline(doc.add_paragraph(),
        "- 值校验：`check_ref()` 对 `SYSTEM:a/b/c` 逐段判定，双向前缀匹配容忍"
        "「国家临床版=WHO 码/核心码扩展」，无表体系返回 `uncovered` 不惩罚。")
    add_md_inline(doc.add_paragraph(),
        "- 标签→权重再估：单纯形网格（步长 0.1，66 组）× `mode ∈ {none, tail_rarity}`，"
        "以标签集 AUROC 择一，总数 <20 或某类 <5 直接拒绝输出。")

    doc.add_heading("2.4 已知缺陷与处置方式（不静默修补）", level=2)
    for txt in [
        "- `ICD-9-CM-3:49.7905/7906` 中的 `7906` 段是解析正则把原文缩写拆成独立编码所致，"
        "属已确认解析缺陷；修补需重跑建图、影响 v0.4 既有快照，故本轮如实记录而不改。",
        "- `hybrid_search` 原为裸 substring，OCR 折行即查不到 → 已修（`text_match.token_matches`），"
        "并已于 2026-12-09 晚在 Mac 端以真实中文图文**复跑证实**（`after_fix` 断言命中，"
        "入库 zh 报告已刷新为修复后版本）。",
        "- `image_asset.ocr_image` 原对带 alpha 图 `convert('RGB')` 致透明区变黑、OCR 归零 → 已修"
        "（`to_rgb_array` 合成白底，复跑同批样本证实）；真实扫描件语料仍缺公开来源。",
        "- ATC 无官方可入表来源，`uncovered` 不参与惩罚（不编造码表），药品类实体仍靠体系错位等既有信号。",
    ]:
        add_md_inline(doc.add_paragraph(), txt)


def build_refs_chapter(doc: Document, sections: dict,
                       names: list[str]) -> None:
    doc.add_heading("第三章 参考资料（如有）", level=1)
    pre = take(sections, CHAPTER3_PREFIXES, names)
    if pre:
        # 开发资料 / 分享要求 原有标题（H2）直接落为本章 H2，不丢题、不改名
        render_blocks(doc, pre, base_level=2)

    doc.add_heading("数据与标准来源（含许可与获取方式）", level=2)
    add_md_inline(doc.add_paragraph(),
        "以下逐条来自仓库内的来源清单，含官方出处、许可与交叉校验方式；"
        "**含原文的派生样本一律不入库**（详见各行许可说明）。")
    for src in SOURCES:
        if not src.exists():
            continue
        doc.add_heading(src.relative_to(ROOT).as_posix(), level=3)
        # 整文件一次渲染：逐块调 render_blocks 会把连续表格行拆成一行一张的小表
        blocks = [b for b in iter_blocks(src.read_text(encoding="utf-8"))
                  if not (b[0] == "heading" and b[2] == 1)]
        render_blocks(doc, blocks, base_level=3)


def _pin_docx_entry_timestamps(path: Path) -> None:
    """docx 本身是个 zip；python-docx 给每个内部条目写当前时间，
    导致同样内容每次 save 出不同字节。重压一遍，条目时间统一成 1980-01-01，
    内容字节不变——这样 build_docx → build_submission 整条链可复现。"""
    with zipfile.ZipFile(path) as src:
        parts = [(i.filename, src.read(i.filename), i.compress_type, i.external_attr)
                 for i in src.infolist()]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as dst:
        for name, data, ctype, attr in parts:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = ctype
            info.external_attr = attr
            dst.writestr(info, data)
    path.write_bytes(buf.getvalue())


def _polish(doc: Document) -> None:
    """统一版式：A4 页边距、正文/标题字体、行距，并清掉 markdown 残留（**粗体**、`代码`）。"""
    for sec in doc.sections:
        sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
        sec.top_margin = sec.bottom_margin = Cm(2.54)
        sec.left_margin = sec.right_margin = Cm(2.8)
    def _ea(style, ea):
        rpr = style.element.get_or_add_rPr()
        rf = rpr.find(qn("w:rFonts"))
        if rf is None:
            rf = rpr.makeelement(qn("w:rFonts"), {})
            rpr.insert(0, rf)
        rf.set(qn("w:eastAsia"), ea)

    n = doc.styles["Normal"]
    n.font.name = "Times New Roman"
    n.font.size = Pt(10.5)
    _ea(n, "宋体")
    n.paragraph_format.line_spacing = 1.4
    n.paragraph_format.space_after = Pt(3)
    for nm, sz in (("Heading 1", 16), ("Heading 2", 14), ("Heading 3", 12.5),
                   ("Heading 4", 11), ("Heading 5", 10.5)):
        try:
            s = doc.styles[nm]
        except KeyError:
            continue
        s.font.name = "Times New Roman"
        s.font.size = Pt(sz)
        s.font.bold = True
        s.font.color.rgb = RGBColor(0, 0, 0)
        rpr = s.element.get_or_add_rPr()
        rf = rpr.find(qn("w:rFonts"))
        if rf is None:
            rf = rpr.makeelement(qn("w:rFonts"), {})
            rpr.insert(0, rf)
        rf.set(qn("w:eastAsia"), "黑体")
    lb = doc.styles["List Bullet"]
    lb.font.name = "Times New Roman"
    lb.font.size = Pt(10.5)
    lb.element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")

    tok = re.compile(r"(\*\*.+?\*\*|`[^`]+`)")

    def _all_paras(container):
        for p in container.paragraphs:
            yield p
        for t in container.tables:
            for row in t.rows:
                for c in row.cells:
                    yield from _all_paras(c)

    for p in _all_paras(doc):
        if p._p.xpath(".//w:drawing"):
            continue  # 图片段不动
        full = "".join(r.text for r in p.runs) or p.text
        if not full or ("**" not in full and "`" not in full):
            continue
        parts = [x for x in tok.split(full) if x]
        for r in list(p.runs):
            r._r.getparent().remove(r._r)
        for part in parts:
            run = p.add_run()
            if part.startswith("**") and part.endswith("**") and len(part) > 4:
                run.text = part[2:-2]
                run.bold = True
            elif part.startswith("`") and part.endswith("`") and len(part) > 2:
                run.text = part[1:-1]
                run.font.name = "Consolas"
                run.element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
            else:
                run.text = part
    # 删掉连续空段（保留每处一个作间隔）
    prev_empty = False
    for p in list(doc.paragraphs):
        if not p.text.strip() and p.style.name == "Normal" and not p._p.xpath(".//w:drawing"):
            if prev_empty:
                p._p.getparent().remove(p._p)
                continue
            prev_empty = True
        else:
            prev_empty = False


def main() -> None:
    md = SRC.read_text(encoding="utf-8")
    sections = split_sections(list(iter_blocks(md)))
    doc = Document()
    build_cover_and_team(doc)

    doc.add_heading("第一章 项目设计思路", level=1)
    # 文档头部的版本说明/更新要点（第一个 H2 之前的块）如实保留，落在必填 H2 之前
    render_blocks(doc, sections.pop("(前言)", []), base_level=2)
    mapping: list[tuple[str, list[str]]] = []
    for h2_title, prefixes in CHAPTER1_H2:
        doc.add_heading(h2_title, level=2)
        got: list[str] = []
        picked = take(sections, prefixes, got)
        mapping.append((h2_title, got))
        if not picked:
            p = doc.add_paragraph()
            r = p.add_run(f"（未匹配到 design.md 中以 {prefixes} 开头的章节，请检查映射表）")
            r.font.color.rgb = RGBColor(0xB0, 0x30, 0x30)
            continue
        # 每个来源章节的 H2 降为 H3、H3/H4 顺移
        render_blocks(doc, picked, base_level=3)

    # 第三章的章节此刻仍在 sections 里，不能算「未映射」——否则会被兜底逻辑抢进第一章
    leftover = [k for k in sections if sections[k]
                and not any(k.startswith(p) for p in CHAPTER3_PREFIXES)]
    if leftover:
        doc.add_heading("其他补充（如有）· 未映射章节", level=2)
        p = doc.add_paragraph()
        r = p.add_run("以下内容不在映射表里，已自动追加以免丢失；请把它们并入合适的必填小节：")
        r.bold = True
        r.font.color.rgb = RGBColor(0xB0, 0x30, 0x30)
        for name in leftover:
            doc.add_paragraph(f"（来自 design.md 章节：{name}）")
            render_blocks(doc, [b for b in sections.pop(name)
                                if not (b[0] == "heading" and b[2] <= 2)],
                          base_level=3)

    build_code_chapter(doc)
    refs_names: list[str] = []
    build_refs_chapter(doc, sections, refs_names)

    # 附录：实证材料（保留旧版内容，不删）
    doc.add_heading("附录 A：实证材料（非模板章节）", level=1)
    doc.add_heading("A.1 工具验证报告", level=2)
    report_path = ROOT / "data/evaluation_report.json"
    if report_path.exists():
        rep = json.loads(report_path.read_text(encoding="utf-8"))
        p = doc.add_paragraph()
        add_md_inline(p, f"离线验证 **{rep['passed']}/{rep['total']}** 项全部通过，覆盖 11 个自研 MCP 工具（含 ALOR 排序）+ 跨文档多跳。")
        tbl = doc.add_table(rows=1, cols=3)
        tbl.style = "Light Grid Accent 1"
        hdr = tbl.rows[0].cells
        hdr[0].text, hdr[1].text, hdr[2].text = "工具", "状态", "验证结果"
        for r in rep["results"]:
            cells = tbl.add_row().cells
            cells[0].text = r["tool"]
            cells[1].text = r["status"]
            cells[2].text = sanitize((r["detail"] or r["error"] or ""))[:60]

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
        doc.add_paragraph("实证截图见文档前部「智能体展示」截图 3（奥沙利铂禁忌问答 3 跳决策链，Nexent 界面端到端）。")

    doc.add_heading("A.4 MCP 调用实证", level=2)
    log_path = ROOT / "data/evidence/mcp_call_log.txt"
    if log_path.exists():
        for line in log_path.read_text(encoding="utf-8").splitlines():
            doc.add_paragraph(sanitize(line))
        doc.add_paragraph("实证截图见文档前部「智能体展示」截图 1/2（Agent 配置页 + 云端 MCP 注册，11/11 工具在线）。")

    # 固定元数据时间戳：否则 python-docx 每次写入 datetime.now()，
    # 导致「重新生成的 Word」逐轮不同，破坏 build_submission 的可复现校验
    cp = doc.core_properties
    stamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    cp.created = cp.modified = cp.last_printed = stamp
    cp.title = "第十一届华为ICT大赛创新赛 · 开发设计文档（赛题3）"
    cp.author = "ICT 赛题3 参赛队"
    cp.last_modified_by = "build_docx.py"
    cp.revision = 1
    _polish(doc)
    doc.save(OUT)
    _pin_docx_entry_timestamps(OUT)
    print(f"Word 文档已生成 → {OUT}")
    print(f"段落数: {len(doc.paragraphs)}, 表格数: {len(doc.tables)}")
    # 按文档线性顺序切出第一章的 H2（第一章 → 第二章 之间），避免混入第二章的小节
    paras = doc.paragraphs
    idx1 = next(i for i, p in enumerate(paras)
                if p.style.name == "Heading 1" and p.text.startswith("第一章"))
    idx2 = next(i for i, p in enumerate(paras)
                if p.style.name == "Heading 1" and p.text.startswith("第二章"))
    ch1_h2 = [p.text for p in paras[idx1:idx2] if p.style.name == "Heading 2"]
    h1 = [p.text for p in paras if p.style.name == "Heading 1"]
    print("H1:", h1)
    print("第一章下 H2:", ch1_h2)
    print("章节映射（模板 H2 ← design.md 章节）:")
    for h2_title, got in mapping:
        print(f"  {h2_title}\n      ← {got}")
    print(f"  第三章 参考资料 ← {refs_names}")
    if leftover:
        print(f"⚠️ 未映射章节 {len(leftover)} 个：{leftover}")


if __name__ == "__main__":
    main()
