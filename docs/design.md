# 赛题 3 · 基于 Nexent 的医疗存量数据资产认知智能体 — 整体设计方案

> 版本 v0.1 ｜ 2026-11-23 ｜ 场景：医疗 ｜ 状态：初赛方案定稿中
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

1. **天然多模态异构**：国家临床路径数据集每份路径同时含**自然语言诊疗规范**（文本）和**按住院日拆解的路径表单**（表格），Word 文档存储。**实测校准（2026-12）**：官方 2019 版发布包 = 169 份 `.doc` + 55 份 `.docx`（无 PDF），55 份 docx 全量扫描 **0 份含真实嵌入图片**——"临床路径"这一文种以文本+表格为主；图表更多见于诊疗指南/说明书扫描类文档。文本+表格两路已落地验证，图文路为 schema 预留 + 规划未实现，诚实评估见第 13 章。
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
- **图文**：图片走 multimodal 模型生成描述 + OCR 文字；描述与 OCR 都进资产，`modality` 标为 `image`/`mixed`。**（规划路径，未落地代码：现实现仅文本/表格两路，docx 内嵌图片会被静默跳过且无占位记录；当前已用数据实测 0 份含图、风险未触发，评估与门禁工具见第 13 章。）**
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

低资源场景下人工审核成本高，不可能全量审核所有候选三元组。ALOR（Assessment of Learned Ontology Reliability）以 `score = 0.4 * U + 0.3 * C + 0.3 * S` 对候选排序（U 不确定性、C 结构信号、S 标准冲突度），只审 Top-20% 即可优先捕获高价值错误，已封装为 MCP 工具 `review_ontology_candidates` 接入 Agent。**当前版本为静态规则排序、无反馈闭环**，未来可扩展为真正的主动学习（以审核反馈更新权重等）。

**评测演进（v0.3 → v0.4 → C 分量重设计，全过程如实呈现）**：

1. **v0.3（51 边）**：容易类 98.0%（约 5× 随机），困难类 16.0%（**低于随机 0.86×**），总体 57.0% 由容易类主导，不能单独引用。
2. **v0.4（纳入 55 份临床路径 docx，348 边）**：总体升至 71.0%，但消融+根因分析（`evaluation/analyze_c_component.py`）**证伪了 C 分量的原设计**：度中心性排序选出的是 hub 边（C-only 总体仅 0.5%），错误三元组的假编码 tail 因不在图中恒得 C=0，反而被系统性压低；`fake_code_value` 归零（0%）。改善实际全部来自 S 分量。（**扩充范围注记**：本次扩充指本体图谱与结构化资产侧——v0.3 51 边 → v0.4 348 边、4446 条资产，本地+云端已随 git 同步；这 55 份 docx 原始文档**尚未上传/索引到 Nexent RAG 知识库**，知识库仍为最初 11 份 PDF / 147 切片，`knowledge_base_search` 暂查不到新文档原文，待手动上传后更新。）
3. **现行版本（C 重设计为 tail_rarity）**：`C = 1 - min(deg(tail), 5)/5`（尾部稀有度，目标越像"图外新节点"越优先审核）。现行评测（10 轮 × 20 错误，`PYTHONHASHSEED=0` 可复现）：**总体 99.0% ± 3.0%（4.96×）、容易类 98.0% ± 6.0%、困难类 100.0%**（编码体系错位 100% + 伪造编码值 0%→100%）。消融显示 tail_rarity 单维与 U/S 完全互补；权重敏感性总体稳定于 99%~100%。旧 degree 模式保留为 `baseline_degree` 对照，改进前后快照均在仓库（`evaluation/active_learning_report*.json`）。

**保留意见（必须如实标注）**：tail_rarity 依赖"合成错误的假编码不在既有图中"这一注入机制——现实中**全新的正确实体（新药名、新检查项目）结构特征相同，会被同样误标**。它是"缺图内佐证"的弱代理而非值校验，**99%/100% 是合成错误设定下的数字，不可外推为真实场景表现**。根本解法：接入完整 ICD-10/ICD-9-CM-3/ATC 代码表做值校验（扩展 S 维度）+ 审核反馈闭环，列为后续工作。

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

> **数据状态注记（2026-12-07）**：v0.4 的 55 份临床路径 docx 已完成解析并纳入**本体图谱/结构化资产侧**（348 边、4446 条资产）；但**尚未上传至 Nexent RAG 知识库**——云端知识库仍为最初 11 份 2023 版骨科路径 PDF / 147 切片，本地为 4 份 PDF / 28 切片。因此图谱类工具（`kg_multi_hop_query`/`trace_decision_chain`/ALOR）已覆盖新数据，而 `knowledge_base_search` 的语义检索暂查不到这 55 份文档原文。上传补索引已列入待办。

---

## 11. 评分点对照与差异化亮点

**评分对照**：
- 多模态统一识别 → 统一资产 Schema（含 image/mixed 预留位）+ 文本/表格两路解析已落地；图文 OCR 为规划路径（当前数据源实测 0 嵌入图，未触发丢失；风险评估与准入门禁工具见第 13 章）。
- 低资源本体半自动构建 → 标准种子 + 弱监督投票 + 人在回路自举 + 版本 diff。
- 算法创新 → ALOR 审核优先级排序：C 分量经根因分析重设计（度中心性→tail_rarity）后总体 99.0% / 困难类 100%（合成错误设定下），过拟合风险与能力边界诚实标注。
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
- **ALOR C 分量（tail_rarity）过拟合风险**：其"尾部稀有度"信号依赖"错误目标不在既有图中"的代理假设，对全新的正确实体会同样误标；99%/100% 为合成错误设定下数字，不可外推为真实场景表现。应对：接入完整 ICD-10/ICD-9-CM-3/ATC 代码表做值校验（扩展 S 维度）+ 审核反馈闭环，列为后续工作；仓库保留 degree 基线快照以完整呈现演进过程。
- **多模态/图文处理（OCR）实现缺口**：赛题原文硬性要求覆盖"文本、表格、图文"三种模态，当前 `med_asset.py` 仅实现文本+表格两路——docx 内嵌图片会被**静默跳过**（无报错、无占位记录、`modality` 不产出 image/mixed），OCR/多模态为设计规划未落地。**实测定级（2026-12）**：官方 2019 临床路径发布包为纯 Word（169 `.doc` + 55 `.docx`，0 PDF）；已解析的 55 份 docx 全量扫描 **0 份含真实嵌入图片**（唯一例外是 1 份文档内 3 个无内容的空白 VML 占位形状）→ 图片丢失在现有数据范围内是**边缘情况，尚未真实触发**。**未来风险点**：若扩展到诊疗指南类文档（CSCO/NCCN 等，常见流程图/生存曲线图）、含结构图/警示图的药品说明书扫描件，现有管线会无痕丢失图片内容。云端 11 份 2023 版骨科路径 PDF 的带图检测因服务器临时不可达待补。**管控措施（已交付）**：`evaluation/detect_pdf_images.py`——零依赖 PDF 嵌入图片检测器（纯 stdlib 解析 `/Subtype /Image`，含对象流解压二次扫描、`/ImageMask` 区分、字节量估计），已用本地样本验证：纯文字 PDF 零误报、含图 PDF 正确检出。建议将其作为**新文档源准入门禁**：每接入一批新文档先跑检测，检出图片内容再决策是否实施 OCR/多模态，避免为未触发的风险提前工程化。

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
