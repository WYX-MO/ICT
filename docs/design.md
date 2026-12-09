# 赛题 3 · 基于 Nexent 的医疗存量数据资产认知智能体 — 整体设计方案

> 版本 v0.2 ｜ 初稿 2026-11-23 ｜ 更新 2026-12-09 ｜ 场景：医疗 ｜ 状态：初赛方案定稿中
>
> **2026-12-08 更新要点**：ALOR 外接标准码表值校验已落地（现行默认 0.5/0/0.5，C 维默认关闭，总体 99.5%、全新正确码误报 0/100）；图文（image/mixed/page）链路已实现并以小规模样本验证；云端知识库经平台解析器扩充至 235 文档 / 1494 切片。详见 4.2 / 5.3 / 10 / 13 章。
>
> **2026-12-09 更新要点**：值校验扩展至《ICD-9-CM-3 手术操作分类代码国家临床版 3.0》（13,688 码，官方来源交叉校验，合成指标零变化），并对自有图谱做全量审计（134 valid / 6 invalid / 1 uncovered，6 条列入复核）；新增**外部真实抽取错误评测**（CMeIE 714 条：现行默认 AUROC 0.639，未超过置信度基线 0.647——负面结果如实入库）；补齐**中文真实图文验证**（说明书栅格化 + 指南位图流程图，字符召回均值 0.965，verdict PASS）。详见 5.3 / 13 章与 `data/SOURCES.md`。
>
> 说明：本文档位于仓库 `docs/design.md`。初赛提交以方案文档为主；Nexent 端到端部署与演示视频后移至决赛阶段。

---
# 原题
## 赛题 3：基于华为 ModelEngine Nexent 打造可进化决策智能体

## 赛题背景

医疗、金融、先进制造、政务等行业沉淀海量多模态异构存量数据，大量数据资产缺少统一认知能力，难以支撑复杂跨文档推理、决策追溯；同时行业普遍存在标注稀缺的低资源场景，知识体系更新迭代快，传统固定知识库难以适配动态业务标准。请参赛队伍构建领域资产认知智能体，实现行业数据价值激活与智能化业务编排。

## 任务要求

- 面向医疗、金融、制造、政务任一或多个行业场景，搭建多模态异构数据资产认知智能体，实现对文本、表格、图文等多元行业数据的统一识别、理解与资产标识。
- 设计低资源场景下领域知识图谱本体半自动化构建方案，实现本体持续动态更新，并支持与对应行业规范、标准体系对齐。
- 深度集成 Nexent 的 MCP 协议与 Skills 编排能力，打造 “检索 - 推理” 双驱动协同智能体执行流。
- 挖掘行业沉睡存量数据资产，实现跨文档多跳知识推理、决策链路可溯源；同时提炼通用业务逻辑，沉淀可复用、可快速部署的 Skill 工作流模板。
- 智能体基于 Nexent 平台可运行。

## 开发资料

可自行下载 Nexent 至本地进行开发

Nexent 代码仓：

- [https://github.com/ModelEngine-Group/nexent](https://github.com/ModelEngine-Group/nexent)（github）
- shturl.cc/blDmn952YmFrac2EUntrzsxwb2NQ（gitcode）

Nexent 官网教程：

- [https://modelengine-group.github.io/nexent/en/user-guide/home-page.html](https://modelengine-group.github.io/nexent/en/user-guide/home-page.html)（英文）
- [https://modelengine-group.github.io/nexent/zh/user-guide/home-page.html](https://modelengine-group.github.io/nexent/zh/user-guide/home-page.html)（中文）

注：中国总决赛为每支队伍提供一卡华为云算力资源支持，使用代金券购买，供 MCP 等自研工具开发调用。

## 分享要求

入围中国总决赛的作品需开源至开源社区（GitCode 或 GitHub）。

# 分析

## 1. 作品定位与核心命题

**一句话**：以「国家临床路径数据集」等权威医疗存量文档为对象，用 Nexent 搭建一个能把异构文档转化为可检索、可推理、可溯源的知识资产，并在低资源条件下让本体持续自我进化的智能体。

拆解赛题的五个要求，对应本方案的五个作答：

| 赛题要求                           | 本方案作答                                           | 拿分关键                  |
| ------------------------------ | ----------------------------------------------- | --------------------- |
| ① 多模态异构数据统一识别/理解/资产标识          | 统一资产 Schema + 解析流水线（文本/表格/图文 OCR）               | 资产标识要结构化、带 provenance |
| ② 低资源本体半自动构建 + 动态更新 + 对齐标准     | 标准即种子骨架 + LLM 弱监督抽取 + 人在回路自举 + 版本化 diff         | "半自动"和"可进化"要能被演示      |
| ③ MCP + Skills 深度集成，"检索-推理"双驱动 | 8 个自研 MCP 工具 + 4 个 Skill 模板 + AgentOS 编排        | 工具是真自研，不是调现成          |
| ④ 跨文档多跳推理、决策可溯源、沉淀复用 Skill     | 每跳绑定 asset_id + 原文引用 + 标准编码，输出决策链               | 溯源要能点回原文              |
| ⑤ 基于 Nexent 可运行                | Docker Compose 部署 + 模型接入 + 知识库 + Agent + A2A 发布 | 现场可演示                 |

---

## 2. 场景与数据选型：为什么选"临床路径"

选它作为"沉睡存量数据"的载体，是因为它同时满足赛题所有刁钻要求：

1. **天然多模态异构**：国家临床路径数据集每份路径同时含**自然语言诊疗规范**（文本）和**按住院日拆解的路径表单**（表格），Word 文档存储。**实测校准（2026-12）**：官方 2019 版发布包 = 169 份 `.doc` + 55 份 `.docx`（无 PDF），55 份 docx 全量扫描 **0 份含真实嵌入图片**——"临床路径"这一文种以文本+表格为主；图表更多见于诊疗指南/说明书扫描类文档。文本/表格/图文三路均已实现（图文 `image_asset.py` 2026-12-08 落地，小规模样本验证，限制见第 13 章）；169 份 `.doc` 已于 2026-12-08 经 **Nexent 平台内置解析器**入云端知识库（1 份失败，见第 10 节注记），自研离线管线与图谱 v0.4 语料仍仅覆盖 55 份 `.docx`。
2. **自带标准锚点**：绑定 ICD 编码与中华医学会指南，可直接对齐 ICD-10 / ICD-9-CM-3 标准——"对齐行业规范"不用硬造。
3. **完整决策链路**："病种 → 诊断依据 → 检查 → 用药/手术 → 出院标准 → 变异处理"就是一条现成的多跳推理链，非常适合做溯源演示。
4. **权威且可得**：中华医学会依据国家官方文件发布，**免费开放且持续更新**——解决"从零没数据"的问题，且"动态更新"有真实语义。
5. **低资源是真低资源**：每个病种路径文档只有几页，没有标注，必须靠标准种子 + 弱监督，正好体现方案价值。

补充数据源（均可公开获取，见第 10 节）：CMeKG（100 万三元组，对齐 ICD/ATC/SNOMED/MeSH）、OpenCMKG（含人工实体对齐标注）、OMAHA 汇知图谱（22 万实体/104 万三元组、季度更新、每条三元组带 source）、国标《中医病证分类与代码》GB/T 15657-2021 与《中医临床诊疗术语》系列、CBLUE/CMB 评测集。

---

## 3. 总体架构

```mermaid
flowchart TB
    subgraph 数据层
        A1[临床路径 Word<br/>文本+表格]
        A2[诊疗指南 PDF]
        A3[药品说明书]
        A4[ICD/ATC/国标<br/>标准体系]
    end

    subgraph 资产认知层[MCP: 资产认知]
        B1[文档解析<br/>文本/表格/OCR]
        B2[统一资产标识<br/>asset_id + provenance]
        B3[实体/关系抽取<br/>弱监督 + LLM]
    end

    subgraph 知识层[MCP: 本体进化]
        C1[标准种子本体]
        C2[候选生成<br/>置信度过滤]
        C3[人在回路审核]
        C4[版本化本体 + 图库<br/>Neo4j/SQLite]
    end

    subgraph 执行层[Nexent AgentOS 编排]
        D1[向量检索<br/>Nexent 知识库]
        D2[图多跳检索<br/>MCP kg_query]
        D3[LLM 推理<br/>本体约束]
        D4[决策链 + 溯源输出]
    end

    subgraph 复用层
        E1[Skill: 资产认知]
        E2[Skill: 本体进化]
        E3[Skill: 临床推理]
        E4[Skill: 决策审计]
    end

    A1 & A2 & A3 --> B1 --> B2 --> B3 --> C2
    A4 --> C1 --> C2 --> C3 --> C4
    C4 --> D2
    B2 --> D1
    D1 & D2 --> D3 --> D4
    B1 & C2 & D2 & D4 -.绑定工具.-> E1 & E2 & E3 & E4

    D4 --> F[Nexent 发布<br/>A2A / 北向 API]
```

**分层职责**：

- **数据层**：只做采集与版权/合规过滤，公开数据，不碰患者隐私。
- **资产认知层**：把异构内容切成"资产单元"，每个单元有稳定 ID、模态、实体、来源、标准对齐、置信度。
- **知识层**：以标准体系为骨架，增量长出本体和图，审核闭环驱动进化。
- **执行层**：检索与推理互相补证，输出可点击回原文的证据链。
- **复用层**：把能力沉淀成 Skill 模板，换一套种子本体即可迁移到金融/政务/制造。

---

## 4. 核心设计一：多模态异构数据资产认知

### 4.1 统一资产 Schema（关键交付物）

每个切分单元存一条 JSON，是所有上层能力的"通用货币"：

```json
{
  "asset_id": "CP-GASTRECTOMY-2023-D3-T2-R5",
  "modality": "table",                 // text | table | image | mixed
  "asset_type": "pathway_order",       // guideline_text | pathway_table | drug_label | code_system | tcm_term
  "source": {
    "doc_id": "CP-2023-0012",
    "title": "胃癌临床路径（2023版）",
    "version": "2023",
    "section": "住院日第3天",
    "locator": "表2 行5 列B",
    "effective_date": "2023-05-01"
  },
  "content": {
    "text": "奥沙利铂 130mg/m² 静脉滴注……",
    "table": {"headers": ["时间","诊疗内容","依据"], "cells": [...]}
  },
  "entities": [
    {"mention": "奥沙利铂", "type": "Drug", "std_id": "ATC:L01XA03", "role": "治疗用药", "conf": 0.94},
    {"mention": "胃癌", "type": "Disease", "std_id": "ICD-10:C16", "conf": 0.97}
  ],
  "relations": [
    {"head": "胃癌", "pred": "recommends_drug", "tail": "奥沙利铂", "evidence_loc": "表2行5"}
  ],
  "provenance": {
    "quote": "……",
    "page": 7,
    "standard_ref": ["ICD-10:C16", "ATC:L01XA03"],
    "source_hash": "sha256:..."
  },
  "ontology_version": "v0.3",
  "confidence": 0.92,
  "created_at": "2026-11-23T10:00:00Z"
}
```

**设计要点**：`asset_id` 用 来源+版本+章节+位置 生成稳定哈希，文档更新时旧资产可比对；`provenance.quote` 保留原文引用，是溯源演示的"证据弹药"。

### 4.2 解析流水线

- **文本**：`python-docx` / `unstructured` 抽取段落与标题层级，按语义段落切片（不按固定字数硬切）。
- **表格**：识别表头、合并单元格、行列坐标 → 转结构化 JSON；表内每一行被视为独立资产单元（`locator` 精确到单元格）。
- **图文**：**已落地（2026-12-08）**——`mcp_server/image_asset.py`（RapidOCR onnxruntime 离线引擎 + pypdf）挂接进 `parse_medical_asset`：docx 内嵌图片产出 `image`/`mixed` 模态资产（`MM-` 前缀 doc_id、OCR 文本入 `content.text`），PDF 页面产出带 `provenance.page` 的 `page` 资产。小规模实测（`evaluation/verify_image_pipeline.py`，14 资产）：检索 3/3 Top-1、合成中文样本 100%（字符级 99.8%）、真实英文 93.0%（96.6%）、**纯文本 docx 输出与挂接前逐字节 hash 一致**（无回归）。限制如实标注：流程图箭头/分支丢失、引擎自报置信度偏乐观、EMF/WMF 矢量图盲区、英文实体对齐暂空（见第 13 章）。**中文真实图文样本已补齐（2026-12-09）**：`evaluation/verify_image_pipeline_zh.py` 用「药品说明书整页人工栅格化（以原文字层作精确真值）4 页 + 指南位图流程图 2 张」共 6 项实测，字符级召回均值 **0.965**（区间 0.886–1.000，全部过 0.85 闸门），检索断言 3/3（含 1 条刻意保留的 known_fail，暴露 `hybrid_search` 裸 substring 遇 OCR 折行即失配）；同时实测 `image_asset.ocr_image` 对带 alpha 通道图片直接 `convert('RGB')` 会致该页 OCR 归零——**验证脚本在内存合成白底绕过，未改主链路**（建议 6 行内修复）。因第三方原文版权（详见 `data/raw/multimodal/real_zh/SOURCES_zh.md`），PDF 与 OCR 文本产物不入库，仅存脱敏聚合报告 `data/evaluation_image_pipeline_zh_report.json`。多模态模型生成图片描述仍为规划路径；历史结论"55 份 docx 实测无嵌入图片、图文路是为未来指南/扫描语料准备"不变。
- **标准化**：所有资产统一写入 Nexent 知识库（切片携带 asset_id/std_id 等 metadata）+ 本地结构化资产库（SQLite/ES，便于按 ID 精确取回）。

---

## 5. 核心设计二：低资源本体半自动构建与动态进化

这是全赛题**差异化最强**的部分。核心思路：**标准不是对齐的目标，而是本体的起点**。

### 5.1 四步法

1. **种子本体（Bootstrapping）** — 从权威标准直接生成初始本体骨架，零标注：
   - 疾病 → ICD-10；手术操作 → ICD-9-CM-3；药品 → ATC；中医病证 → GB/T 15657-2021；《中医临床诊疗术语》系列提供疾病/证候/治法术语。
   - 关系模式参考 CMeKG 与 OMAHA Schema：`disease—需检查→exam`、`disease—推荐用药→drug`、`order—依据→guideline`、`drug—禁忌→population` 等。
   - 产出 `ontology/v0.1.yaml`：类、属性、关系、约束（domain/range）、标准编码映射表、同义词词典。

2. **弱监督候选抽取（Silver Standard）** — 不用人工标注：
   - 用种子实体词典对文档做词典匹配 → 银标注实体。
   - LLM few-shot（每类关系 3-5 个示例，示例来自种子本体）抽取新实体/关系/属性，**强制输出证据句**。
   - 三路投票：`词典命中 + LLM 抽取 + 已有 KG 存在`，一致率高 → 高置信度；不一致 → 低置信度。
   - 只把高置信度候选自动入库，低置信度进入待审核队列。

3. **人在回路自举（Human-in-the-loop）** — 让系统越用越准：
   - 审核通过的三元组回写为金标注，并**自动追加为下一轮 few-shot 示例**（自举）。
   - 用户纠错（"这个实体应归到 X 类"）写入 Nexent 记忆管理，作为长期领域约定，后续抽取直接遵守。

4. **版本化与增量更新（进化）** — "可进化"要看得见：
   - 本体带 `ontology_version` / `effective_date` / `deprecated` 字段。
   - 新文档进来只抽取增量部分；对同一 asset 的新旧版本做**三元组 diff**，生成变更报告。
   - 对齐时新增/废弃的标准编码映射单独成表，人工确认后发布新版本。
   - 演示时展示 `v0.1 → v0.3` 的 diff 报告，就是"动态更新"最直观的证据。

### 5.2 对齐标准的实现

`align_to_standard(mention, type)`：
- 路径 A：同义词词典 + 编辑距离/拼音（处理"胃癌""胃恶性肿瘤"）。
- 路径 B：向量相似度，在 ICD/ATC/国标术语向量库中检索 top-k。
- 路径 C：规则约束（域/范围检查，例如"手术操作"只能对齐 ICD-9-CM-3）。
- 三路融合排序，返回 `std_id + 相似度 + 备选列表`；低于阈值标记 `pending_mapping` 并生成映射建议供审核。

### 5.3 审核优先级排序（ALOR）与诚实评测

低资源场景下人工审核成本高，不可能全量审核所有候选三元组。ALOR（Assessment of Learned Ontology Reliability）以 `score = α·U + β·C + γ·S` 对候选排序（U 不确定性、C 结构信号、S 标准冲突度），只审 Top-20% 即可优先捕获高价值错误，已封装为 MCP 工具 `review_ontology_candidates` 接入 Agent。**现行默认 α=0.5、β=0（C 维关闭）、γ=0.5，且 S 维启用外接标准码表值校验**；tail_rarity/degree/novelty 保留为对照开关，MCP 输出把关闭态显式标注为 `centrality_status="disabled"`（不误读为"算出 0"）。**当前版本仍为静态规则排序、无反馈闭环**，未来可扩展为真正的主动学习（以审核反馈更新权重等）。

**评测演进（v0.3 → v0.4 → C 重设计 → 值校验接管，全过程如实呈现）**：

1. **v0.3（51 边）**：容易类 98.0%（约 5× 随机），困难类 16.0%（**低于随机 0.86×**），总体 57.0% 由容易类主导，不能单独引用。
2. **v0.4（纳入 55 份临床路径 docx，348 边）**：总体升至 71.0%，但消融+根因分析（`evaluation/analyze_c_component.py`）**证伪了 C 分量的原设计**：度中心性排序选出的是 hub 边（C-only 总体仅 0.5%），错误三元组的假编码 tail 因不在图中恒得 C=0，反而被系统性压低；`fake_code_value` 归零（0%）。改善实际全部来自 S 分量。（**扩充范围注记，2026-12-08 更新**：本次扩充当时指本体图谱与结构化资产侧——348 边、4446 条资产；这 55 份 docx 与 169 份 .doc 已于 2026-12-08 经 Nexent 平台上传入 RAG 知识库（147 → **1494 切片**），详见第 10 节注记。）
3. **C 重设计（tail_rarity 过渡版本）**：`C = 1 - min(deg(tail), 5)/5`（尾部稀有度），总体 99.0% ± 3.0%、困难类 100%、fake_code 0→100%。但消融同时暴露其机制依赖："假编码不在既有图中"——对**全新正确实体**（表内真实、图内未出现）会同样误标，属过拟合保留意见。
4. **反例实锤 + 值校验接管（现行默认）**：受控反例证实上述担忧——植入 100 个"国标表内真实存在、图内未出现"的正确新编码，旧默认（C=tail_rarity）**误报 100/100**。为此把判定升级为"编码在**官方标准库**里是否真实存在"：`mcp_server/std_codebook.py` 解析仓库内置《ICD-10-国家临床版2.0》（35,862 条，纯 stdlib 零依赖，双向前缀匹配；接入当时 ICD-9-CM-3/ATC 无官方表 → 如实 `uncovered` 不惩罚、不编造，其中 ICD-9-CM-3 已于 2026-12-09 补齐，见第 5 条），S 维新信号 `VALUE_NOT_IN_STD=0.9`（格式合法但表内不存在；取 0.9 而非 1.0 是给码表版本滞后留缓冲）。启用后：探针误报 **0/100**，`fake_code_value` 仍 **49/50**——伪造码的捕获不再依赖合成注入机制。现行默认评测（10 轮 × 20 错误，`PYTHONHASHSEED=0`）：**总体 99.5% ± 1.5%（4.97×）、容易类 100%、困难类 99.0%（编码体系错位 100% + 伪造编码值 49/50）、全新正确码误报 0/100**。对照：去C + 值校验关 = 75.0%（fake_code 0/50），证明接管成立。

5. **值校验扩展到手术操作体系（2026-12-09 现行）**：接入国家卫健委《手术操作分类代码国家临床版 3.0》（国卫办医函〔2020〕438 号；福建省卫健委转发附件与山东第二医科大学附属医院 2022-11-25 镜像两份 xlsx 的主表「主要编码」集合一致，交叉校验后取用，共 **13,688 码**）。`COVERED_SYSTEMS` 由 `{ICD-10}` → `{ICD-10, ICD-9-CM-3}`，ATC 仍无官方表、维持 `uncovered` 不惩罚。顺带修掉一个**会主动制造误伤**的缺陷：`check_ref` 原先把 `ICD-9-CM-3:50.22/50.3` 整串当作单个码判定，导致图谱里 6 条"斜杠并列多码"的手术编码全部被误判 invalid；现按 `/` 逐段判定（任一段表外才判 invalid）。合成评测数字不变（注入伪码全是 ICD-10 形态）：总体仍 **99.5% ± 1.5%**、`fake_code_value` **49/50**、探针误报 **0/100**——这恰好说明新增覆盖没有以牺牲既有指标为代价。真正的增量证据有两处：
   - **真实图谱全量自查**（`evaluation/audit_std_codes.py`，非合成注入）：v0.4 的 297 条边、141 个编码引用 → **134 valid / 6 invalid / 1 uncovered**；分体系 ICD-10 **90/2**、ICD-9-CM-3 **44/4**。手术编码从"无法判定"变成"可判定且已判出问题"。
   - **体系级定向验证**（评测报告新增 `system_probes`）：各体系独立构造"图外但表内真实"的新码与"类目改写"伪码。现行默认配置下两体系的真实新码误伤均为 **0/25**；关值校验 + `tail_rarity` 则 **25/25** 全部误伤（复现过拟合质疑，且证明该缺陷在手术码上同样成立）。伪码判出：ICD-10 **23/24**、ICD-9-CM-3 **12/23**——后者另 11 条是"改写后撞上表内合法码"，即手术码类目空间稠密（00–99 大量占用），随机改位很容易造出**真码**，故该体系的分母必须这样解释才不失真。

6. **换真实错误重跑（2026-12-09，外部数据集 CMeIE）**：为直接回答"合成错误是不是太简单"，改用抽取器在 CMeIE（中文医学信息抽取公开数据集，CC BY-NC-SA 4.0）上**真实产生**的对/错样本重排——714 条（错误 653 / 正确 61，错误占 91.5%），脚本 `evaluation/eval_real_errors_cmeie.py`，聚合指标 `evaluation/active_learning_report_cmeie_real.json`（派生样本含数据集原文，按许可不入库；获取与转换脚本见 `evaluation/external/`）。结果不粉饰：
   - **能用的信号几乎没有**：信号普查显示 714 条**无一携带 `std_ref`**，刚接入的标准码值校验在这批数据上完全不触发（"纯 S"配置只有 1 档不同分值、AUROC 恰好 0.5）；抽取器自报 `conf` 仅取 0.75 / 0.80 / 0.85 三档，且正确与错误样本的分布几乎重合。
   - **排序能力**：现行默认 AUROC **0.639**，`C=tail_rarity` **0.665**（本批最好），而**抽取器置信度升序这一平凡基线就是 0.647**——即在这批真实错误上 ALOR 并未跑赢"直接按置信度排"，只比随机（0.5）好一截。
   - **工作点没有信息量，故不引用它当成绩**：Top-10%（71 条）precision 97.2%，但错误基率本身 91.5%，**lift 仅 1.06×**、recall 10.6%；对照"全标可疑"平凡上界 precision 91.5% / recall 100%。九成样本都是错时，precision 高不代表排序有用——这正是把 AUROC 定为主指标的原因。
   - **有价值的是按错误子类的分层**：`wrong_relation` 24 条中 **19 条**被排进 Top-10%（该类 79% 被捞出），`spurious_object` 46/303、`surface_variant` 4/184，而 **`generic_mention` 0/142 全部沉底**。说明现有 U（置信度 + 锚点缺失 + 支持度）+ S（domain/range）信号与"关系/实体错配"型错误相关，对"泛指表述被误当实体"这类需要语境判断的错误基本无感。
   - **对合成数字的含义做出修正**：换成真实错误后指标大幅回落（99.5% → AUROC 0.64），说明合成注入衡量的是"规则能否抓到它被设计来抓的那类错误"，而非"规则在开放世界能找到多少真错"。两组数字在文档与报告中始终**分开呈现、不互相背书**；本轮按"只用作评测、不改抽取器"处理（抽取器在 CMeIE 上的表现不是本赛题交付项）。

**诚实边界（现行版本）**：值校验覆盖 ICD-10 + ICD-9-CM-3，**ATC 仍无官方表 → `uncovered` 不参与惩罚**（不编造码表）；双向前缀匹配是"国家临床版 = WHO 码/核心码扩展"的必要妥协，代价是合成伪码存在放行（ICD-10 侧约 17% 的 Z90 系；手术码侧表现为扩展位改写如 `04.0700X068` 因主码 `04.0700` 存在而判 valid）——宁可漏判不误伤正确码；判"编码是否存在"不判"是否挂对地方"（语义错配仍靠 S 维 domain/range + 人工）。真实图谱自查已查出 **6** 条 invalid 边并全部列入待复核：ICD-10 侧 `H05.302`、`D59.001`（原文如此，国标表查无）；手术码侧 `49.7905`、`49.7906`、`55.5108` 系**逐字照抄临床路径原文**，经全工作簿检索（3.0 / 增加 / 修改 / 停用 / 2.0 五表）确认不在国临版 3.0 内，疑为医保版编码或原文错码；第 4 条 `ICD-9-CM-3:49.7905/7906` 中的 `7906` 段是解析正则把原文缩写 `49.7905/7906` 拆成独立编码的产物，属**已确认的解析缺陷**，本轮按"不改抽取器、如实记录"处理，未静默修补。99.5% 仍是合成错误设定下的数字，不可外推真实场景（真实错误上的实测见第 6 条：AUROC 0.639，未超过抽取器置信度基线 0.647）。各阶段快照（v0.3 / degree / tail_rarity / 值校验首轮 / 现行 / 手术码表接入）均保留于 `evaluation/active_learning_report*.json`，真实数据自查结果在 `data/standards_audit.json`，真实错误排序结果在 `evaluation/active_learning_report_cmeie_real.json`。

---

## 6. 核心设计三：检索-推理双驱动与可溯源决策

### 6.1 双驱动协同流

```
用户问题
  ↓
[检索驱动] 向量检索(知识库) + 图检索(MCP) + 编码检索(std_id)
  ↓ 得到候选证据与子图
[推理驱动] LLM 在本体约束下规划下一步：
  - 证据够 → 出结论
  - 证据不足 → 生成"补充检索指令"（指定实体/关系/hop）→ 回到检索
  ↓ 迭代直至满足或达 max_hops
[输出] 决策链 JSON + 自然语言结论
```

关键点：**推理不是黑盒**，每一步都输出结构化状态：

```json
{"step": 1, "entity": "胃癌", "relation": "recommends_drug", "target": "奥沙利铂",
 "evidence_ref": ["CP-GASTRECTOMY-2023-D3-T2-R5", "guide-2023-s4.2"],
 "std_ref": ["ICD-10:C16", "ATC:L01XA03"], "conf": 0.91}
```

### 6.2 最终输出（可溯源决策链）

```
问题：II 期胃癌患者住院第 3 天为何使用奥沙利铂？

实体识别：胃癌(ICD-10:C16) / II期 / 住院日第3天
跳1 胃癌 --推荐治疗--> 奥沙利铂   [证据: 路径表2行5 + 指南§4.2 | conf .93]
跳2 奥沙利铂 --药物类别--> 铂类化疗药 [证据: ATC L01XA03 | conf .98]
跳3 II期 --对应治疗阶段--> 辅助化疗 [证据: 路径表单 住院日第3天 | conf .87]
结论：依据《胃癌临床路径（2023版）》住院日第3天用药规范……
溯源资产：CP-...-R5, guide-2023-s4.2, ATC:L01XA03  （可点击回原文）
整体置信度：0.89
```

---

## 7. MCP 工具集设计（自研，FastMCP + SSE）

运行方式：`mcp.run(transport="sse", port=8000)`，Nexent 内注册 URL `http://host.docker.internal:8000/sse`，服务名 `med_asset_mcp`（仅字母/数字/下划线/连字符）。工具用 `@mcp.tool(name=..., description=...)`，类型注解生成 schema，返回带证据的 JSON 字符串，错误信息友好化，密钥走环境变量。

| 工具 | 输入 | 输出 | 作用 |
|---|---|---|---|
| `parse_medical_asset` | file_uri, asset_type | 资产 JSON 数组 | 解析文本/表格/图文并标识 |
| `extract_ontology_candidates` | asset_id, ontology_version | 候选实体/关系 + 证据句 + 置信度 | 弱监督抽取 |
| `align_to_standard` | mention, entity_type, top_k | std_id + 相似度 + 备选 | 标准对齐 |
| `kg_upsert` | triples_json, ontology_version, reviewer | 写入结果 + diff | 版本化入库 |
| `kg_multi_hop_query` | start_entity, max_hops, relation_filter | 路径 + 每跳 provenance | 图多跳检索 |
| `hybrid_search` | query, top_k, filters | 带 asset_id 的证据片段 | 向量/关键词/编码融合 |
| `trace_decision_chain` | question, reasoning_trace_json | 结构化决策链 | 溯源输出 |
| `review_candidate` | candidate_id, decision, note | 审核结果 + 是否触发新版本 | 人在回路 |

> 上表为核心 8 工具；实现另含 2 个辅助工具（`ontology_status`、`ontology_version_diff`）与 1 个算法创新工具（`review_ontology_candidates`，ALOR，见 5.3），MCP 共暴露 **11 个工具**（云端注册界面 11/11 实证，见 `docs/nexent_agent_design.md` 4.6 节）。

> 工具实现骨架示例（以 `align_to_standard` 为例）：
> ```python
> from fastmcp import FastMCP
> mcp = FastMCP("MedAsset MCP Server")
>
> @mcp.tool(name="align_to_standard", description="Align a medical mention to ICD/ATC/GB standards")
> def align_to_standard(mention: str, entity_type: str, top_k: int = 3) -> str:
>     # 词典 + 向量 + 规则三路融合
>     results = aligner.align(mention, entity_type, top_k)
>     return json.dumps(results, ensure_ascii=False)
>
> if __name__ == "__main__":
>     mcp.run(transport="sse", port=8000)
> ```

---

## 8. Skills 工作流模板设计（可复用、可快速部署）

每个 Skill 是一个独立目录：`SKILL.md`（触发条件/步骤/输出规范）+ 提示词 + 绑定的 MCP 工具清单 + 示例。挂载到 Workbench / Agent 即可运行。

| Skill | 触发 | 流程 | 复用价值 |
|---|---|---|---|
| `asset-cognition` | "上传/解析文档" | parse → 标识 → 入库知识库 | 换解析规则即可复用至任意行业文档 |
| `ontology-evolve` | "更新本体/新标准发布" | candidates → align → review → upsert → diff | 换种子标准即可迁移到金融/政务 |
| `clinical-reasoning` | 医疗问题 | hybrid_search → kg_query → 迭代推理 | 通用"检索-推理"骨架 |
| `decision-audit` | "给出依据/审计" | trace_decision_chain → 证据表 | 通用"可溯源输出"骨架 |

**迁移演示**：把种子本体换成"政务服务事项分类 + 法规层级"，同一套 Skill 即可用于政务政策问答——这就是赛题要的"提炼通用业务逻辑"。

---

## 9. 在 Nexent 上的落地配置步骤

1. **部署**：git clone Nexent（锁定 release tag，仓库重构频繁）→ `docker compose up -d`。
2. **模型管理**：接入 OpenAI 兼容模型（华为云 ModelEngine / 代金券算力），做连通性验证。
3. **知识库**：上传解析后的资产切片，metadata 带 `asset_id / std_id / source / version`。
4. **MCP 服务**：启动自研 FastMCP Server（SSE 8000）→ Agent 开发页 → Select Agent Tools → MCP Configuration → 填名称 `med_asset_mcp` 与 URL → 工具出现在列表 → 勾选挂载。
5. **Agent 配置**：系统提示词写入"检索-推理双驱动"协议；挂载 MCP 工具 + 知识库 + 本地搜索 + 记忆；开启 human-in-the-loop 用于审核。
6. **Skills**：导入 4 个模板并挂载到 Agent / Workbench。
7. **评估**：CBLUE/PromptCBLUE + CMB + 自建多跳溯源评测集（人工核对证据链）。
8. **发布**：发布为 A2A Agent / 调用北向 API，并准备开源仓库（GitCode 或 GitHub）。

---

## 10. 数据源与标准清单

| 类别 | 资源 | 用途 | 可得性 |
|---|---|---|---|
| 核心存量数据 | 国家临床路径数据集（中华医学会，Word，含文本+表格，绑定 ICD） | 主数据源、多跳推理载体 | 免费公开、持续更新 |
| 医学 KG | CMeKG（~100 万三元组，对齐 ICD/ATC/SNOMED/MeSH） | 种子关系模式、实体链接 | 开源 |
| 医学 KG | OpenCMKG（6 万实体/35 万三元组，含人工对齐标注） | 低资源对齐方法参考 | 开源（学术） |
| 医学 KG | OMAHA 汇知图谱（22 万实体/104 万三元组，季度更新，三元组带 source） | 溯源设计参考、本体对齐参考 | 会员/试用 |
| 标准 | ICD-10、ICD-9-CM-3（卫健委临床版） | 疾病/手术对齐 | 公开 |
| 标准 | ATC 药品分类 | 药品对齐 | 公开 |
| 标准 | GB/T 15657-2021 中医病证分类与代码、GB/T 中医临床诊疗术语（疾病/证候/治法） | 中医本体对齐 | 国家标准全文公开系统 |
| 评测 | CBLUE / PromptCBLUE、CMB、CMExam | 效果验证 | 开源 |

> 合规：只用公开发布数据，不使用真实患者病历；所有引用保留来源，不存储隐私信息。

> **数据状态注记（2026-12-08 更新）**：本体图谱/结构化资产侧为 v0.4（348 边、4446 条资产，语料 = 55 份 docx）。**Nexent RAG 知识库已于 2026-12-08 经 Web 界面扩充**：上传 55 份 docx + 169 份 `.doc`（`.doc` 走平台内置解析器，自研离线管线仍 docx-only），云端知识库达 **235 份 / 1494 切片 / 18.7MB**（text-embedding-v4；ES count 实测 = 1494）；本地知识库维持 4 份 PDF / 28 切片。失败如实记录：169 份 `.doc` 中 1 份解析失败（`颅前窝底脑膜瘤临床路径（2019年版）.doc`，error_code 000401），界面 235 = 成功数（PG 有效行 236 − 1 FAILED；其中 docx 行 56 = 55 批次 + 1 份早期样例原发性肝细胞癌）。检索抽测：「口腔念珠菌病」（docx 病种）与「肺良性肿瘤」（仅 .doc 病种）的 ES `match` Top-1 均命中对应文件——图谱类工具与 `knowledge_base_search` 现已双侧覆盖扩充数据。

---

## 11. 评分点对照与差异化亮点

**评分对照**：
- 多模态统一识别 → 统一资产 Schema + **文本/表格/图文三路均已实现**：图文路（`image_asset.py`：RapidOCR 离线 OCR，image/mixed/page 模态、MM- 前缀资产）已挂接 `parse_medical_asset` 并小规模验证（检索 3/3 Top-1、合成中文 100%/99.8%、真实英文 93.0%/96.6%、**中文真实图文 6 项字符召回均值 96.5%**、纯文本输出 hash 无回归）；限制如实列于第 13 章。云端知识库已扩充至 235 文档 / 1494 切片（11 PDF + 55 docx + 169 doc）。
- 低资源本体半自动构建 → 标准种子 + 弱监督投票 + 人在回路自举 + 版本 diff。
- 算法创新 → ALOR 审核优先级排序：演进链 degree（证伪）→ tail_rarity（反例实锤：表内真实新码误报 100/100）→ **外接标准码表值校验接管、C 默认关闭**；现行默认总体 99.5% / 全新正确码误报 0/100 / fake_code 49/50（合成设定下数字），覆盖/匹配语义/语义错配等边界诚实标注（5.3 节）。
- 标准对齐 → ICD/ATC/国标三路融合对齐 + 待映射队列。
- MCP/Skills 集成 → 8 个真自研 MCP 工具 + 4 个可复用 Skill 模板。
- 检索-推理双驱动 → 迭代补证协同流，推理步骤结构化。
- 多跳溯源 → 每跳绑定 asset_id + 原文引用 + 标准编码，可点击回原文。
- 可运行 → Nexent Docker 部署 + A2A 发布 + 开源仓库。

**四个亮点**：
1. **以国家临床路径为真实"沉睡资产"**：文档形态天然异构，决策链天然完整，比自造数据更有说服力。
2. **标准即本体骨架**：低资源下不从零标注，且天然"对齐标准"——同时回答赛题两个难点。
3. **进化可演示**：审核自举 + 版本 diff + Nexent 记忆，"可进化"不是口号。
4. **Skill 可迁移**：医疗验证后换种子本体即可跨行业复用，直接命中"沉淀通用业务逻辑"。

---

## 12. 实施路线图（MVP 优先）

| 阶段 | 目标 | 产出 |
|---|---|---|
| P0 环境 | Nexent 起服务、模型接入、数据下载 | 可对话的空白 Agent |
| P1 最小闭环 | 单病种路径文档 → 解析 → 资产标识 → 知识库 → 带引用问答 | parse_medical_asset + hybrid_search |
| P2 本体 | 种子本体 + 候选抽取 + 标准对齐 + 图库 | ontology v0.1 + align + kg_upsert |
| P3 推理溯源 | 多跳查询 + 迭代推理 + 决策链 | kg_multi_hop_query + trace_decision_chain |
| P4 进化与复用 | 人在回路 + 版本 diff + 4 个 Skill + 评估 + 开源 | 完整可演示作品 |

建议 P1 就做出可演示效果，再逐步加深，避免一开始陷在知识图谱工程里。

---

## 13. 风险与应对

- **Nexent 版本迭代快**（仓库大量重构）：锁定 release tag，MCP 接口按官方 FastMCP/SSE 约定实现，减少对内部 API 依赖。
- **医疗合规**：只用公开数据，不碰患者隐私；保留来源引用。
- **模型幻觉**：证据绑定 + 本体 domain/range 约束 + 低置信度强制走审核，禁止无证据结论。
- **华为云算力/网络**：MCP Server 与 Nexent 同 VPC 或可路由地址；Docker 内用 `host.docker.internal`；密钥走环境变量。
- **数据获取**：若国家临床路径下载受限，退而用 CMeKG/OpenCMKG + 公开指南 PDF 复现同类流水线（方案不变，仅换数据源）。
- **ALOR 结构信号的过拟合风险（已闭环，残余边界如实列）**：tail_rarity 的"图外即可疑"代理假设曾被受控反例实锤——植入 100 个"国标表内真实、图内未出现"的正确新编码，旧默认误报 **100/100**。**解法已落地**：S 维接入外接标准码表值校验（`mcp_server/std_codebook.py`，ICD-10 国家临床版 35,862 条 + ICD-9-CM-3 国家临床版 13,688 条，判"编码是否真实存在"这一可判定事实），现行默认关闭 C 维 + 开启值校验：探针误报 **0/100**、fake_code 仍 **49/50**、总体 **99.5%**（合成设定）。残余边界：ATC 仍无官方表 → `uncovered` 不惩罚（不编造码表）；前缀匹配放行部分伪码（ICD-10 侧约 17% Z90 系，手术码侧为扩展位改写形态）；判存在不判搭配（语义错配仍靠 S 规则+人工）；无反馈闭环。已落地证据分三层：合成侧 10 轮评测 + 真实图谱 `evaluation/audit_std_codes.py` 全量自查（v0.4 141 引用 → 134 valid/6 invalid/1 uncovered，6 条全部列入人工复核）+ 真实抽取错误排序（外部 CMeIE 714 样本，`evaluation/eval_real_errors_cmeie.py`：现行默认 AUROC **0.639**、tail_rarity 0.665，**未超过抽取器置信度基线 0.647**，且因该类样本无编码引用，值校验在此不发力——真实错误上的排序能力明显弱于合成设定，已如实记入文档而非只报合成数字）。各阶段快照（degree/tail_rarity/值校验首轮/手术码表接入）保留于 `evaluation/` 以完整呈现演进。
- **多模态/图文处理（OCR）——已实现，小规模样本验证，边界如实列**：赛题硬性要求"文本、表格、图文"三模态，当前三路均有代码：文本/表格（`med_asset.py`，长期验证）；图文（`image_asset.py`，2026-12-08 交付）——RapidOCR（onnxruntime，离线）+ pypdf，docx 内嵌图片 → `image`/`mixed` 资产（MM- 前缀）、PDF 页面 → `page` 资产带页码，挂接 `parse_medical_asset`（`include_images=True`），**纯文本 docx 输出与挂接前逐字节 hash 一致**，历史数据零回归；未装多模态依赖时优雅降级（不影响其余工具）。实测（`evaluation/verify_image_pipeline.py`，14 资产）：检索 3/3 Top-1；文字保真合成中文 **100%（字符级 99.8%）**、真实英文 **93.0%（96.6%）**。**已知限制**：真实英文样本之外，中文真实图文已于 2026-12-09 补齐并实测（说明书栅格化 4 页 + 指南位图流程图 2 张，字符召回均值 0.965、6/6 过 0.85 闸门、检索 3/3；`evaluation/verify_image_pipeline_zh.py`），但**底稿为"人工栅格化"而非真实扫描件**（真实扫描件仍缺公开可用语料），且流程图页出现"认字但版式顺序丢失"（召回 0.922 而全局字符准确率仅 0.335）；`image_asset.ocr_image` 对 RGBA 图直接转 RGB 导致透明区变黑、OCR 归零，属**已确认主链路缺陷**（本轮只在验证脚本内绕过，未改 `mcp_server/`）；流程图**箭头/分支方向丢失**（OCR 只保文字，结构需后续版面分析）；OCR 引擎自报置信度偏乐观，不可当准确率用；EMF/WMF **矢量图是检测盲区**；低 dpi 叠不同解码路径会整段漏检（150dpi 经 pypdf 取图时该页 2 行丢失）；英文实体对齐暂空。**历史结论不变**：55 份 2019 版临床路径 docx 实测 0 嵌入图片——图文路是为未来指南类/扫描件语料提前准备的；`evaluation/detect_pdf_images.py`（零依赖 PDF 图片检测器）继续作为新文档源准入门禁。云端 11 份 2023 版骨科 PDF 的带图检测仍待补测。`.doc` 语料：已随 2026-12-08 知识库扩充由 **Nexent 平台内置解析器**入库 168/169（1 份失败，见第 10 节），自研离线管线仍未支持 `.doc`。

---

## 14. 开源仓库规划（决赛要求）

```
nexent-med-cognition/
├── README.md                # 作品介绍 + 演示视频 + 一键部署
├── docs/design.md           # 本文档
├── mcp_server/              # 自研 FastMCP 工具（8 个）
├── ontology/                # 种子本体 + 版本 + diff 报告
├── skills/                  # 4 个 Skill 模板
│   ├── asset-cognition/
│   ├── ontology-evolve/
│   ├── clinical-reasoning/
│   └── decision-audit/
├── data/                    # 数据获取脚本 + 样本 + LICENSE/来源声明
├── evaluation/              # 评测集 + 评分脚本
└── deploy/                  # docker-compose overlay + Nexent 配置说明
```

---

**下一步建议**：先做 P0（部署 Nexent + 模型接入 + 下载一份临床路径样本），我可以帮你写部署脚本和第一版 `parse_medical_asset` MCP 工具。
