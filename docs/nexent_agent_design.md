# Nexent 智能体设计说明（第二份交付物 · 基础稿）

> 版本：v0.2 ｜ 初稿 2026-12-06 ｜ 更新 2026-12-11（人在回路试点 39 条决定回写、12.4× 富集、95 条自指边清理；此前 12-09：值校验接入 ICD-9-CM-3 国临版 3.0 + 图谱全量审计、CMeIE 真实抽取错误评测 + PR 阶梯重构、审核成本-收益换算、标签→权重再估闭环、主链路 RGBA/折行两处修复、中文真实图文 OCR 验证 PASS）｜ 适用赛题：第十一届华为 ICT 大赛 · 开发赛赛题 3
> 场景：医疗 ｜ 平台：华为 ModelEngine Nexent（本地 v2.8.5 / 云端 v2.9.0）
> 配套文档：`docs/design.md`（第一份交付物：整体技术设计方案）、`agent.md`（跨会话交接文档）
>
> **撰写原则**：本文只描述仓库代码、`data/evidence/` 实证和 `agent.md` 交接记录中**已经存在**的实现；规划中或尚未落地的内容明确标注为「规划中 / 待补」，不凭空编造。涉及密码、API Key 的位置一律写占位说明，不随提交材料公开。

---

## 0. 导读：本文对应赛题的哪项要求

赛题交付物第 2 项要求：「Nexent 平台上智能体整体设计思路及详细说明，包含 Agent 配置的完整细节描述，例如模型信息、工具信息、知识库信息、调用关系图、调试迭代经验、示例问答截图等等，同时附上需要同步提交的 json 文件、知识库和 MCP 等文件的说明。」

| 赛题要求项 | 本文对应章节 |
|---|---|
| 智能体整体设计思路 | 第 2 章 整体架构设计 |
| Agent 配置完整细节（模型/工具/知识库） | 第 3 章 Agent 配置详解 |
| MCP / Skill 集成 | 第 4、5 章 |
| 知识库与 JSON 文件说明 | 第 6 章、第 11 章 |
| 调用关系图 | 第 2.3、2.4 节，第 8.1 节 |
| 调试迭代经验 | 第 10 章 |
| 示例问答与截图 | 第 8 章（6 项截图已补齐） |
| 部署说明 | 第 9 章 |

---

## 1. 智能体定位与能力边界

### 1.1 一句话定位

以国家临床路径数据集、药品说明书、ICD 国家标准为对象，基于 Nexent 构建一个能把异构存量文档转化为**可检索、可推理、可溯源**知识资产的「医疗临床路径资产认知智能体」；在低资源（无标注）条件下，以标准体系为种子让本体持续进化。

### 1.2 角色定位

Agent 在系统中扮演三种角色，按问题类型自动切换：

| 角色 | 触发场景 | 主要工具 |
|---|---|---|
| **临床路径问答助手** | 用户询问病种诊疗规范、用药、手术、适用对象与编码 | `knowledge_base_search` + `kg_multi_hop_query` + `trace_decision_chain` |
| **资产认知工程师** | 用户上传文档，要求解析、标识、检索资产 | `parse_medical_asset` + `hybrid_search` |
| **本体维护审核员** | 要求构建/更新本体、对齐标准、查看进化 | `extract_ontology_candidates` / `align_to_standard` / `kg_upsert` / `review_candidate` / `ontology_version_diff` |

Agent 不是通用聊天机器人：所有回答以「证据三要素」（`asset_id` + 原文引用 `quote` + 标准编码 `std_ref`）为交付标准，无证据不结论。

### 1.3 能力边界

| 能做 | 不做 / 限制 |
|---|---|
| 基于已入库的临床路径 PDF 切片回答诊疗规范、编码、禁忌等问题 | 不回答知识库中不存在的证据；检索不到时明确回复「未找到相关证据」 |
| 解析 `.docx` 临床路径为统一资产 JSON，标识文本/表格/内嵌图片（图文）单元 | 自研离线管线仅支持 `.docx`（`.doc` 需转换）；云端知识库的 169 份 `.doc` 经 **Nexent 平台内置解析器**入库（见 6.4 节） |
| 把实体对齐到 ICD-10 / ICD-9-CM-3 标准编码，并用两张官方国标表（ICD-10 国家临床版 35,862 条 + ICD-9-CM-3 国家临床版 13,688 条）校验编码真伪 | 不提供患者个体诊断、治疗建议，不用于真实临床决策 |
| 在图库上做多跳检索并输出每跳可溯源决策链 | 自研 MCP 工具只读本地 JSON/SQLite，**不包含云端知识库文档**；云端问答必须先走 `knowledge_base_search` |
| 审核候选项、触发本体版本升级并展示 v0.1→v0.3 的 diff | 低置信度候选不自动入库，必须走人工审核；不编造标准编码 |
| 通过 Skill 模板把工作流迁移到其他行业 | 跨行业迁移需自行替换种子本体与实体词典，不在本次医疗验证范围内 |

### 1.4 设计原则

1. **证据优先**：先检索再推理，结论必须能点回原文。
2. **标准即骨架**：低资源下不从零标注，用 ICD/ATC 标准生成种子本体。
3. **工具解耦**：工具实现（`med_asset.py` / `ontology.py`）与 MCP 协议层（`server.py`）分离，可离线独立验证。
4. **可进化**：本体带版本号，候选审核回写为金标注，版本 diff 让「进化」可演示。
5. **可迁移**：能力沉淀为 4 个 Skill 模板，换种子标准即可复用至金融/政务/制造。

---

## 2. 整体架构设计

### 2.1 赛题要求 → Nexent 组件 → 本仓库实现的映射

| 赛题要求 | Nexent 平台组件 | 本仓库实现 |
|---|---|---|
| 多模态异构数据统一识别/资产标识 | 知识库上传 + 工具调用 | `parse_medical_asset`（文本/表格切分、稳定 `asset_id`、`provenance`） |
| 低资源本体半自动构建 + 动态更新 + 对齐标准 | Agent 工具编排 + 记忆 | `extract_ontology_candidates`、`align_to_standard`、`kg_upsert`、`review_candidate`、`ontology_version_diff` + SQLite 图库 |
| MCP + Skills 深度集成，「检索-推理」双驱动 | MCP Configuration、Agent Tools、Skills 挂载 | 自研 FastMCP Server（8+2 工具）+ 4 个 `SKILL.md` + 系统提示词协议 |
| 跨文档多跳推理、决策可溯源 | 知识库 `knowledge_base_search` + Agent 编排 | `kg_multi_hop_query`、`hybrid_search`、`trace_decision_chain` |
| 基于 Nexent 平台可运行 | Nexent v2.8.5 / v2.9.0 Docker Compose + Agent/A2A | 本地与云端两套环境全链路跑通（详见第 9 章） |

### 2.2 分层架构图

```mermaid
flowchart TB
    subgraph D[数据层：公开权威存量数据]
        D1[国家临床路径 docx / PDF]
        D2[药品说明书]
        D3[ICD-10 国家临床版 2.0 xlsx]
    end

    subgraph P[资产与知识层：自研 FastMCP Server · SSE 8000]
        P1[parse_medical_asset<br/>统一资产 JSON]
        P2[extract_ontology_candidates<br/>align_to_standard]
        P3[kg_upsert<br/>SQLite 图库 v0.1→v0.3]
        P4[hybrid_search<br/>kg_multi_hop_query]
    end

    subgraph N[Nexent 平台层]
        N1[知识库 ES<br/>本地 28 / 云端 1494 切片]
        N2[knowledge_base_search<br/>Nexent 自带检索工具]
        N3[AgentOS 编排<br/>系统提示词 + 模型]
        N4[Skill 模板 ×4]
        N5[记忆 / 人在回路]
    end

    subgraph O[输出层]
        O1[trace_decision_chain<br/>结构化决策链]
        O2[结论 + 决策依据 + 原文引用 + 标准编码]
    end

    D1 --> P1
    D2 --> P1
    D3 --> P2
    P1 --> P2 --> P3 --> P4 --> N3
    D1 -->|PDF 上传入库| N1 --> N2 --> N3
    N4 -.绑定工具/工作流.-> N3
    N5 -.审核回写.-> P3
    N3 --> O1 --> O2
```

### 2.3 运行时调用关系图（云端端到端案例）

```mermaid
sequenceDiagram
    participant U as 用户
    participant W as Nexent Web (【云端IP，见内部文档】:8800)
    participant A as Agent test1 (agent_id=5)
    participant K as knowledge_base_search (ES 知识库)
    participant M as MedAsset MCP (172.18.0.1:8000/sse)
    participant L as LLM qwen3.7-plus

    U->>W: 三踝骨折切开复位内固定术的适用对象有哪些 ICD-10 编码？
    W->>A: 会话请求 + 系统提示词 + 已挂工具列表
    A->>K: 检索「三踝骨折 切开复位内固定术 适用对象」
    K-->>A: 官方 PDF 切片（147 切片库命中，evidence asset_id=a1）
    A->>M: trace_decision_chain(question, reasoning_trace_json)
    M-->>A: 决策链 JSON（每跳绑定 evidence_ref / quote / std_ref）
    A->>L: 证据 + 回答协议约束，生成结论
    L-->>A: S82.801 / S82.811 + ICD-9-CM-3:79.36
    A-->>U: 简短结论 + 决策依据 + 原文引用 + 标准编码
```

### 2.4 「检索-推理」双驱动协同流

```
用户问题
  ↓
[检索驱动] knowledge_base_search（Nexent ES，首选）
           + hybrid_search（本地资产 JSON）
           + kg_multi_hop_query（SQLite 图库）
           + align_to_standard（标准编码）
  ↓ 得到候选证据与子图（每条带 asset_id / quote / std_ref）
[推理驱动] LLM 在本体约束下判断：
  - 证据充分 → 组织结论
  - 证据不足 → 换关键词或增大 max_hops，回到检索
  ↓ 迭代至满足或达到 max_hops（默认 3，防止无限循环）
[输出] trace_decision_chain → 决策链 JSON + 自然语言结论
```

> 关键设计：推理过程不是黑盒。每一步都输出 `{step, entity, relation, target, evidence_ref, std_ref, conf}` 结构化状态，低置信度或空证据强制补检索。

---

## 3. Agent 配置详解

### 3.1 配置项总表

| 配置项 | 本地 v2.8.5 | 云端 v2.9.0 |
|---|---|---|
| Agent 名称 | `test1` | `test1`（`agent_id=5`） |
| 创建方式 | Agent 开发页创建并挂载 | **必须界面新建**，再用 SQL 绑工具/改提示词（见 9.4 节） |
| 模型 | OpenAI 兼容模型（凭据见 `Operations.md`，本文不公开） | `qwen3.7-plus` |
| 系统提示词 | `docs/agent_system_prompt.md` | 同左，约 1,208 字 |
| 知识库 | `clinical-pathway-2023`（4 份 PDF / 28 切片） | ES 索引 `1-681baaad...`（**235 份文档 / 1494 切片**，11 PDF + 55 docx + 169 doc，2026-12-08 扩充，见 6.4） |
| MCP 服务注册名 | `mcpserver1` | 服务进程 `medasset-mcp`（systemd） |
| MCP URL | `http://host.docker.internal:8000/sse` | `http://172.18.0.1:8000/sse` |
| 挂载工具 | 自研工具 + 知识库检索 | `knowledge_base_search` + 10 个自研工具（8 主 + 2 辅助） |
| 租户 | 默认租户 | `【真实租户ID，见内部文档】`，另有占位租户 `tenant_id`；配置对两者都写入 |
| 成员角色 | 超管 | 超管 + 成员 `mem1`/`mem2` 已提升为 ADMIN（v2.9.0 的 USER 无 Agent 创建权限） |

### 3.2 模型配置

- 模型通过 Nexent「模型管理」接入 OpenAI 兼容接口（华为云 ModelEngine / 代金券算力），做连通性验证后供 Agent 选用。
- **Embedding 模型坑**：v2.9.0 的 `base_url` 必须显式带 `/embeddings` 后缀；v2.8.5 会自动补，v2.9.0 不会，否则向量化请求 404。
- API Key 只保存在平台/环境变量中；仓库 `Operations.md` 内记录的密钥**不复制入本文**，提交材料前应确认不外泄。
- LLM 可插拔：自研工具侧的抽取/对齐实现以规则+词典弱监督为主，可在 `align_to_standard` 中通过 OpenAI 兼容接口注入 LLM 增强，URL/Key 走环境变量，不写死厂商。

### 3.3 工具挂载清单

| 工具名 | 来源 | 类别 | 作用 |
|---|---|---|---|
| `knowledge_base_search` | Nexent 自带 | 检索（**首选**） | 检索 Nexent 知识库（ES 切片），云端问答必经入口 |
| `parse_medical_asset` | 自研 | 资产认知 | 解析 `.docx` 为统一资产 JSON（文本/表格/内嵌图片三路；图片经 `image_asset.py` OCR 成 `image`/`mixed` 资产，MM- 前缀，带 `asset_id` 与 `provenance`） |
| `extract_ontology_candidates` | 自研 | 弱监督抽取 | 从资产中抽取候选实体/关系，返回证据句与置信度 |
| `align_to_standard` | 自研 | 标准对齐 | 对齐 ICD-10 / ICD-9-CM-3 / ATC，返回 `std_id` 与相似度 |
| `kg_upsert` | 自研 | 知识入库 | 三元组版本化写入 SQLite 图库，返回 added/skipped/diff |
| `kg_multi_hop_query` | 自研 | 图检索 | 从实体 BFS 多跳查询，返回每跳路径与 provenance |
| `hybrid_search` | 自研 | 混合检索 | 在本地资产 JSON 中按词/实体/编码检索，返回带 `asset_id` 的片段 |
| `trace_decision_chain` | 自研 | 决策溯源 | 把推理轨迹组装为可溯源决策链 JSON |
| `review_candidate` | 自研 | 人在回路 | 单条 status 回写（approve→gold / reject→rejected，reviewer=human）；版本增长由 `kg_upsert` 入库触发，审核本身不改版本 |
| `ontology_status` | 自研（辅助） | 状态查看 | 查看种子本体、图库统计与版本列表 |
| `ontology_version_diff` | 自研（辅助） | 进化证据 | 对比两个本体版本的三元组差异 |

> 8 个主工具 + 2 个辅助工具均由 `mcp_server/server.py` 以 `@mcp.tool` 暴露；Nexent 自带 `knowledge_base_search` 不在此文件中。

### 3.4 知识库与记忆

- 知识库挂载见第 6 章。切片侧负责语义召回，图库/资产侧负责精确溯源，两者互补。
- 人在回路：`review_candidate` 审核通过后将该条三元组状态回写为 `gold`（只动单条、不伪造版本升级）；审核轨迹与 `reviewer` 字段写入 SQLite `triples` 表，本体版本增长由批量 `kg_upsert` 入库触发，作为进化证据。
- 记忆管理：设计文档中规划把用户纠错写入 Nexent 记忆作为长期领域约定（规划中，云端当前主要使用提示词 + 工具链）。

### 3.5 发布方式

- 设计目标：发布为 A2A Agent / 北向 API 供外部系统调用（`docs/design.md` 第 3、9 章）。
- 当前状态：本地与云端均以 Nexent Web 界面问答完成端到端验证；A2A 发布作为后续演示项（规划中）。

---

## 4. MCP 工具集设计

### 4.1 服务实现与协议

- 实现：`mcp_server/server.py`，`FastMCP("MedAsset MCP Server")`，`mcp.run(transport="sse", host="0.0.0.0", port=8000)`。
- 端口可通过 `MCP_PORT` 环境变量覆盖；端点 `/sse`。
- Nexent 注册：服务名只允许字母/数字/下划线/连字符。仓库 README 推荐 `med_asset_mcp`；本地实际注册为 `mcpserver1`。
- v2.8.5 同时支持 SSE 与 Streamable HTTP：URL 以 `/sse` 结尾走 SSE，以 `/mcp` 结尾走 streamable-http。
- 依赖版本：本地 venv `fastmcp 4.2.5`，云端 venv `fastmcp 4.1.8`（云端 pip 源最高版本，代码兼容）。
- 工具实现与协议层分离：`med_asset.py`（解析）、`ontology.py`（图库）可脱离 Nexent 独立运行，便于离线验证。

### 4.2 八个自研工具详解

| 工具 | 关键输入 | 关键输出 | 实现要点 |
|---|---|---|---|
| `parse_medical_asset` | `file_uri`, `asset_type="auto"` | 资产 JSON 数组 | 段落按语义切分、表格逐行成资产；`asset_id=doc_id-S序号`，`confidence` 随标准编码/实体数提升 |
| `extract_ontology_candidates` | `asset_id`, `ontology_version="v0.1"` | 候选实体/关系 + `quote` + `conf` + `status` | 从 `data/samples/*.json` 读资产；每个实体产出「是实体」候选，关系按原资产 relations 产出 |
| `align_to_standard` | `mention`, `entity_type`, `top_k=3` | `std_id` + `system` + `similarity` + `source` + `matched`/`scanned_rows`/`codebook` | 三路融合：资产精确命中 → 国标表中文包含匹配（全表 35,862 行、进程内索引缓存；`scanned_rows` 让"码表没有"与"没扫到"可区分）→ 实体类型到标准体系的约束映射 |
| `kg_upsert` | `triples_json`, `ontology_version=None`, `reviewer` | `added/skipped/total` + version | 以 `(head,pred,tail,version)` 去重；每条绑定 `asset_id/quote/std_ref/conf/status`；版本留空自动落**最新版+0.1**（不再默认污染种子版）；`subject/relation/object/evidence/confidence` 别名自动归一，缺 `head/pred/tail` 显式报错；无 `asset_id` 的边落 `unverified` 不自称可信 |
| `kg_multi_hop_query` | `start_entity`, `max_hops=3`, `relation_filter` | `paths_found` + 每跳 `head/pred/tail/asset_id/quote/std_ref/conf/hop` | BFS 展开（DISTINCT 防跨版本重复挤占），路径按平均置信度降序，最多返回 10 条 |
| `hybrid_search` | `query`, `top_k=5`, `filters` | 带 `asset_id` 的证据片段 + `standard_ref` + `source` | 按 token 命中正文与标准编码加权打分（编码命中权重 0.5）；覆盖顶层样例与 `pathways/` 子目录；折行 token 有去空白回退 |
| `trace_decision_chain` | `question`, `reasoning_trace_json` | `chain` / `num_hops` / `overall_conf` / `traceable` | 逐跳绑定 `evidence_ref/std_ref/quote/conf/unverified_ref`；`traceable = 链非空 ∧ 所有跳均有 evidence_ref ∧ 引用的 asset_id 全部存在于资产库`（空链与伪造引用都不再算可溯源） |
| `review_candidate` | `candidate_id`（数字行 id）, `decision`, `note` | `status` / `rows_updated` / `new_ontology_version=None` / `version_bump_triggered=False` | 只认 triples 表行 id、单条回写（通过 → `gold`，拒绝 → `rejected`，`reviewer=human`）；不做整资产批量改状态，也不伪造版本升级——本体版本增长由 `kg_upsert` 的批量入库触发 |

### 4.3 两个辅助工具

- `ontology_status()`：返回种子本体类/关系/标准体系字典，以及图库统计（三元组数、版本列表、按关系分布）。
- `ontology_version_diff(old_version="v0.1", new_version="v0.2")`：返回 `added` / `removed` / `unchanged_count`，**累积语义**（一个版本的集合 = 版本号 ≤ 它的全部行之并集，兼容"全量快照"与"增量写入"两种入库来源；版本不存在显式报错），是「本体可进化」的直接证据。

### 4.4 工具与 Skill 绑定关系

| Skill | `allowed-tools` |
|---|---|
| `asset-cognition` | `parse_medical_asset`, `hybrid_search` |
| `ontology-evolve` | `extract_ontology_candidates`, `align_to_standard`, `kg_upsert`, `review_candidate`, `ontology_version_diff` |
| `clinical-reasoning` | `hybrid_search`, `kg_multi_hop_query`, `align_to_standard` |
| `decision-audit` | `trace_decision_chain`, `hybrid_search` |

### 4.5 离线验证

`evaluation/verify_mcp_tools.py` 不依赖 Nexent，直接调用工具实现函数，输出 `data/evaluation_report.json`：**15/15 PASS**（正向验证 + 契约反向断言：伪造引用不可溯源、asset_id 拒绝批量改状态、缺字段报错、不存在版本报错；2026-12-11 复跑）。

| 检查项 | 结果摘要 |
|---|---|
| `parse_medical_asset` | 98 个资产 / 94 个实体 |
| `extract_ontology_candidates` | 候选数 2 |
| `align_to_standard` | `ICD-10:C22.0` |
| `kg_upsert + kg_multi_hop_query` | 17 |
| `hybrid_search` | 43 命中 |
| `trace_decision_chain` | 1 跳，traceable=true |
| `review_candidate` | 触发版本升级 |
| `ontology_version_diff` | 新增 8 / 删除 0 |
| `review_ontology_candidates` | 3 候选排序正常；默认配置返回 `centrality_status="disabled"` 与 `code_check` 字段 |
| `cross_document_multi_hop` | 1 条跨文档路径 |

另有 `evaluation/verify_standards.py`：国标校验命中率 100%（`data/samples/alignment_check.json`，35,862 条标准中 `C22.0` 命中 `C22.000`）；图文链路专项验证 `evaluation/verify_image_pipeline.py`（见第 12 章「多模态」行）与中文真实图文 `evaluation/verify_image_pipeline_zh.py`（说明书栅格化 4 页 + 指南位图流程图 2 张，6 项全过 `char_recall ≥ 0.85` 闸门，verdict PASS，`data/evaluation_image_pipeline_zh_report.json`）；真实抽取错误排序 `evaluation/eval_real_errors_cmeie.py`（外部 CMeIE 714 条，AUROC 0.639，负面结果一并入库）。

### 4.6 Nexent 云端 MCP 服务注册实证（截图）

新云端服务器（`【云端IP，见内部文档】`，移动+电信双线路）部署最新 ALOR 集成后，Nexent v2.9.0 工具管理界面确认 **11/11 工具**全部注册成功。工具列表：

- 8 个核心工具：`parse_medical_asset`、`extract_ontology_candidates`、`align_to_standard`、`kg_upsert`、`kg_multi_hop_query`、`hybrid_search`、`trace_decision_chain`、`review_candidate`
- 2 个辅助工具：`ontology_status`、`ontology_version_diff`
- 1 个新增 ALOR 集成工具：**`review_ontology_candidates`**（本体候选审核优先级排序，对应 25% 评分项的算法创新性交付）

![Nexent MCP 服务 med_asset_mcp 已注册 11/11 工具（含新增 review_ontology_candidates）](screenshots/mcp_tools_11_11.png)

**证明要点**：截图显示服务名 `med_asset_mcp` 状态为「11/11 个工具」，工具列表包含 `align_to_standard`（对齐 ICD-10/ICD-9-CM-3/ATC 标准编码）、`extract_ontology_candidates`（弱监督抽取候选实体/关系）、`hybrid_search`（混合检索证据片段）、`kg_multi_hop_query`（多跳路径决策溯源）、`kg_upsert`（候选三元组版本化写入）等。这印证：算法创新（ALOR）已通过 MCP 协议真正接入 Agent，而非停留在离线脚本层，满足赛题「MCP+Skills 深度集成」评分要求。

---

## 5. Skill 模板设计

### 5.1 组织方式

每个 Skill 是一个独立目录，核心文件为 `skills/<name>/SKILL.md`，采用 YAML frontmatter 声明 `name` / `description` / `version` / `allowed-tools`（v2.9.0 云端用 `allowed-tools` 字段，已同步至 `/root/nexent-data/skills/asset_owner_tenant_id/`）。正文包含触发条件、工作流、输出规范与复用指南。

### 5.2 四个 Skill

| Skill | 触发条件 | 工作流 | 输出 / 复用价值 |
|---|---|---|---|
| **asset-cognition** | 上传医疗文档 / 要求解析标识资产 | `parse_medical_asset` → 校验资产字段 → `hybrid_search` 验证可检索 → 输出统计 | 资产 JSON + 单元/实体统计；换实体词典与 `asset_type` 可迁至金融/政务/制造 |
| **ontology-evolve** | 构建/更新本体、新标准发布、对齐标准 | 种子本体 → `extract_ontology_candidates` → `align_to_standard` → `kg_upsert` → `review_candidate` → `ontology_version_diff` | 本体版本 + 图库统计 + 版本 diff；换种子标准即可跨行业 |
| **clinical-reasoning** | 跨文档、多跳医疗问题 | `hybrid_search` + `kg_multi_hop_query` + `align_to_standard` → 判断是否补检索（≤3 跳） | 结论 + 决策链 + 整体置信度；通用「检索-推理」骨架 |
| **decision-audit** | 「给出依据 / 审计 / 溯源 / 证据是什么」 | `trace_decision_chain` → 逐跳 `hybrid_search` 复核 → 输出证据表 | 决策链 JSON + Markdown 证据表；通用「可溯源输出」骨架 |

### 5.3 编排关系

```mermaid
flowchart LR
    Q[用户请求] --> S1[asset-cognition<br/>文档→资产]
    Q --> S2[ontology-evolve<br/>候选→审核→版本]
    Q --> S3[clinical-reasoning<br/>检索↔推理]
    Q --> S4[decision-audit<br/>决策链→证据表]
    S1 -->|资产 JSON 入知识库| S3
    S2 -->|图库三元组| S3
    S3 -->|推理轨迹| S4
```

### 5.4 迁移方法

- 医疗 → 政务：种子本体换成「政务服务事项分类 + 法规层级」，实体词典换为事项名称，Skill 工作流不变。
- 医疗 → 金融：种子本体换成行业分类代码 / 监管规则，复用「弱监督候选 + 标准对齐 + 人在回路 + 版本 diff」四步法。
- 换模态：图文文档增加 OCR 步骤，把描述写入 `content.text`，`modality` 标为 `image/mixed`——**该路径已落地**：`mcp_server/image_asset.py`（RapidOCR onnxruntime 离线引擎 + pypdf）已挂接进 `parse_medical_asset`，小规模样本已验证（14 资产、检索 3/3 Top-1、合成中文 100%/99.8%、真实英文 93.0%/96.6%；中文真实样本——药品说明书栅格化 + 指南位图流程图共 6 项，字符召回均值 0.965、全部过 0.85 闸门——亦已验证；边界与限制见第 12 章「多模态/图文处理」行）。

### 5.5 算法创新衔接：ALOR 本体候选审核优先级排序

`mcp_server/active_learning_review.py` 实现「本体候选审核优先级排序（ALOR，Assessment of Learned Ontology Reliability）」，已封装为 MCP 工具 `review_ontology_candidates` 接入 Agent（见 4.6 节 11/11 工具截图），作为 `ontology-evolve` Skill 的候选筛选增强。**当前为静态规则排序；标签→权重再估接口已实现但定位为离线诊断**（`mcp_server/review_feedback.py`；12-09 跑批时点生产库无复核标签故拒绝出结论，12-11 试点回写 53 行后重估可运行但 `deploy_recommended` 仍 False，在线路径不自动调参），扩展方向：

- 打分公式：`score = α·U + β·C + γ·S`，**现行默认 α=0.5、β=0、γ=0.5（C 维默认关闭）+ S 维启用外接标准码表值校验**。
  - `U` 不确定性：`1 - conf` + 标准锚点缺失惩罚 + 支撑稀疏惩罚；
  - `C` 结构信号：**默认关闭**（`centrality_mode="none"`）。历史模式保留为对照开关：`tail_rarity`（尾部稀有度 `1 - min(deg(tail),5)/5`）与 `degree`（head/tail 度中心性均值，最早版本）。MCP 输出中关闭状态以 `centrality_status="disabled"` 显式标注（`centrality` 字段为 `null`），避免误读为"计算出 0"；
  - `S` 标准冲突度：本体 domain/range 违反、标准编码体系错位、同体系多编码冲突，以及**值校验**——"编码格式合法但官方标准库中不存在"直接命中 `VALUE_NOT_IN_STD=0.9`。数据底座 `mcp_server/std_codebook.py`：纯 stdlib 解析仓库内置两张国标 xlsx——《ICD-10-国家临床版2.0》（35,862 条）与《ICD-9-CM-3-国家临床版3.0》（国卫办医函〔2020〕438 号，取 3.0/增加/修改 三表并集 13,688 条，"停用"不作 valid 依据），双向前缀匹配（国家临床版是 WHO 首发码扩展，`C22.0 ⊂ C22.000`；手术核心码是主码缩写，`79.36 ⊂ 79.3600` 均判 valid）；原文用斜杠并列多码时（`ICD-9-CM-3:50.22/50.3`）逐段判定，任一段表外才判 invalid，避免把合法并列码误伤；ATC 仓库内**无官方码表 → 如实返回 uncovered、不惩罚、不编造**；表缺失/损坏时静默降级为不校验。
    - 裸编码兜底（对"ZZZ.999"这类不带体系前缀的尾实体）：仅当 `pred=对应标准编码` 时按 ICD-10/ICD-9-CM-3 形态分别送码表判定；形态合法但表外 → `VALUE_NOT_IN_STD`；**明显是编码尝试但形态非法**（如位数越界、混入非法字符）→ `CODE_FORMAT_INVALID=0.95` 且该候选**置顶钉死**（`hard_invalid=true`，排序键第一位、不参与加权竞争），报告中以 `pinned_hard_invalid` 计数——此前裸尾实体因缺冒号被当作"非编码"整体跳过校验，U 一压就让明显坏码沉底；
  - 预算边界：`review_ratio≤0` 时返回**空队列**而非保底 1 条（选不出"值得审"就不该硬凑）；

**评测演进（诚实呈现全过程，各阶段快照均保留于 `evaluation/`）**：

1. **v0.3 基线（51 边小图）**：容易类 98.0%、困难类 16.0%（低于随机 0.86×）、总体 57.0%——总体数字主要由容易类驱动，不可单独引用。
2. **v0.4 数据扩充（纳入 55 份临床路径 docx，344 行 / 296 条唯一边）**：总体 71.0%、困难类 50%。分层与消融揭示改善几乎全部来自 S 分量（编码体系错位 5%→100%）；**C 分量原设计（度中心性）被证伪**——C-only 消融跌至 0.5%，根因分析（`evaluation/analyze_c_component.py`）表明"度数高=风险高"在本错误模型下方向性错误，`fake_code_value` 归零（0%）。
3. **C 重设计（tail_rarity 过渡版本）**：`C = 1 - min(deg(tail),5)/5`，总体 99.0% / 困难类 100% / fake_code 0→100%。但该信号依赖"假编码不在既有图中"的注入机制，**对全新正确实体会同样误标**（过拟合保留意见）。
4. **反例实锤 + 值校验接管（现行默认）**：保留意见被受控反例证实——在图中植入 100 个"国标表内真实存在、但图内未出现过"的正确新编码，tail_rarity 旧默认**误报 100/100**。启用 S 值校验后：探针误报 **0/100**，而 `fake_code_value` 仍抓到 **49/50**（漏掉一例 Z90.9x 系"合法首位截断"，属前缀匹配已知边界）——**99%+ 不再依赖合成注入机制**。现行默认（0.5/0/0.5 + 值校验，10 轮 × 20 错误，`PYTHONHASHSEED=0` 可复现）：**总体 99.5% ± 1.5%（5.0× vs 随机 20%）、容易类 100.0%、困难类 99.0%（编码体系错位 100% + 伪造编码值 49/50）、全新正确编码误报 0/100**。对照组：去C + 值校验关闭时跌至 75.0%（fake_code 0/50），证明值校验接管了 tail_rarity 原有的抓伪造职责，且依据是事实（表内存在性）而非结构巧合。
5. **值校验扩展到手术操作体系（2026-12-09）**：接入《ICD-9-CM-3 手术操作分类代码国家临床版 3.0》（13,688 码，官方来源与交叉校验见 `data/SOURCES.md` 2b 节），手术编码由"无表可判、`uncovered` 不惩罚"进入可判定范围。**合成指标保持不变**（总体仍 99.5% ± 1.5%、`fake_code_value` 49/50、探针误报 0/100）——因为既有注入伪码全是 ICD-10 形态，这一不变本身就是"新增覆盖没有拿既有指标换数字"的证据。增量证据见下方"真实数据副产品"与"体系级定向验证"两条。
6. **用真实抽取错误重排（2026-12-09，外部数据集 CMeIE）**：把评测对象从合成注入换成抽取器在 CMeIE 上真实犯下的错误——714 条（错 653 / 对 61，错误占 91.5%），脚本 `evaluation/eval_real_errors_cmeie.py`，报告 `evaluation/active_learning_report_cmeie_real.json`。因类极不平衡，主指标定为与阈值无关的 AUROC，并取 Top-5/10/20/30% 预算阶梯、按错误子类拆召回。结果如实记录：现行默认 AUROC **0.639**、`C=tail_rarity` **0.665**，与抽取器自身置信度升序基线 **0.647** 同档；**≤20% 小预算下两者总召回差 ≤0.5pp，即 ALOR 没赢**。分化出现在 30% 预算与错误构成上：`spurious_object` 召回 0.310 vs 0.191、`wrong_relation` 0.792 并列高位，代价是 `generic_mention` 0.451 vs 0.669 被排后；按人工处置成本加权（高危 1.0 / 可归一 0.5 / 低风险泛指 0.3，权重是明示假设，未加权数字同时保留）后 **30% 预算高危加权召回 0.316 vs 0.269（+4.7pp）**，tail_rarity 配置 0.391（+12.3pp）。可辩护的结论因此是「**ALOR 重排了审核队列的错误构成，把必须逐条人工判的结构类错误集中提前**」，而非「排序更准」。信号普查同时界定上限：这批样本**零条带编码引用**（值校验无从触发，「纯 S」仅 1 档分值、AUROC 恰好 0.5）、`conf` 只有三档且对错分布重合。

7. **排序→工时换算（2026-12-09）**：`evaluation/cost_benefit_model.py` 以真实图库 344 条边（跑批时点全为 `auto`；12-11 试点后已有 53 行复核标签）跑现行默认 ALOR，按声明的成本假设（逐条 3 分钟 / 批量规则 0.4 分钟 / 长尾抽检 10%×1 分钟，**主观前提需人工复核**）比较三种策略：A 全量逐条 **17.2 小时（2.15 人日）**；B 只审 Top-10%（34 条）1.7 小时但 310 条**未经检验**；C 分层处置（Top-10% 逐条 + 10–30% 批量 + 其余抽检）**2.56 小时、省 85.1%**。队列有效性：`data/standards_audit.json` 的 6 条 invalid 编码边在现行默认队列中名次为第 **9/10/11/13/14/15**，全命中最小预算 **Top-4.4%**——⚠️ 同段必须写明的循环性：这 6 条本就是 S 维值校验查出的，"排在前面"只证明审计结论流进了审核队列，不是独立排序证据；关掉值校验后同 6 条散落至第 194–338 名（Top-10% 内 0 命中）。漏检与节省成对给出：以 CMeIE 真实错误阶梯为覆盖率锚（Top-10%=0.106 / Top-30%=0.312），2%/5%/10% 先验错误率下 Top-10% 预算预计漏检 6.2/15.6/31.1 条。**结论口径：ALOR 是审核队列的排序器，不是"把 344 条压成 34 条"的过滤器**；344 边仅 22 档不同分值、Top-K 切点附近存在并列块，故 Top-K 具体位置不具唯一性。报告 `data/cost_benefit.json`。

8. **最小反馈闭环（2026-12-09）**：写入侧 `review_candidate`（通过→`status='gold'`、拒绝→`'rejected'`、`reviewer='human'`）本就存在，缺的是读取侧，故新增 `mcp_server/review_feedback.py`（`labels_from_db` + 单纯形网格 `reestimate`：66 组权重 × {none, tail_rarity}，以标签集 AUROC 择优，**样本量守卫** 总数 ≥20 且每类 ≥5）。`evaluation/eval_feedback_loop.py` 三段验证：① 跑批时点（12-09）生产库 **0 条**人工复核 → 重估按守卫拒绝（不给假结论）；12-11 试点回写 39 条决定后已有 53 行真实标签，重估可运行但结论不变；② 合成标签（20 错+80 对，拟合/留出各半）再估**收回原默认 (0.5,0,0.5)**、留出集 AUROC Δ **0.0**——只证明接口可用；③ CMeIE 真实标签、固定 40% 拟合池 / 60% 留出集，随机抽样审核 4 轮 → 留出集 AUROC **0.645→0.697（中位增益 +0.0497）**、Top-20% 高危加权召回 0.206→0.243。**判定 `deploy_recommended=False`**：再估 4/4 轮选中 `tail_rarity`，而 2026-12-08 受控反例已证它对新码 100/100 误报——闭环在这里是**诊断工具**（暴露信号集对"图外即稀有"的隐性依赖），不是可投产的自适应调参。附带发现（对生产流程有直接含义）：只审队列前段的 `queue` 策略 284 条标签里仅 4 条正确样本，负类不足使重估 **4/4 轮被守卫拒绝**，即"**自我出题效应**"——估权重必须留随机抽审配额。文档统一口径：**静态规则排序 + 已实现的权重再估接口（诊断用途，未接入在线路径）**，不写"自适应学习已上线"。

**必须如实标注的能力边界**：

- **覆盖边界（2026-12-09 更新）**：值校验覆盖 ICD-10 + ICD-9-CM-3（国家临床版 3.0，13,688 码）；**ATC 仍无官方表可入**，`uncovered` 不参与惩罚（不编造码表），药品类实体仍靠体系错位等既有 S 信号。接入手术码表的同时修正了一个反向风险：`check_ref` 原把 `ICD-9-CM-3:50.22/50.3` 整串当单码判，会把图谱中 6 条并列多码全部误判 invalid；现逐段判定。
- **匹配语义代价**：双向前缀匹配是"国家临床版=WHO 码/核心码扩展"的必要妥协。ICD-10 侧约 **17%** 的 Z90 系合成伪造码被判 valid 放行；手术码侧体现为扩展位改写（如 `04.0700X068` 因主码 `04.0700` 存在而放行）。设计上宁可漏判也不误伤正确码。
- **判存在、不判搭配**：值校验回答"编码是否真实存在"，**不能回答"编码是否挂对了地方"**（语义错配仍需 S 维 domain/range 规则与人工审核）。
- **真实数据副产品（已从"偶发发现"升级为固定审计）**：`evaluation/audit_std_codes.py` 对图库 344 行（全版本；去重后 141 个编码引用，v0.4 快照 296 条口径结论相同）做全量判定 → **134 valid / 6 invalid / 1 uncovered**（分体系 ICD-10 90/2、ICD-9-CM-3 44/4）。6 条 invalid 全部列入待人工复核：`H05.302`、`D59.001`（ICD-10 侧）；`49.7905`、`49.7906`、`55.5108` 逐字照抄自临床路径原文，但经全工作簿检索（3.0/增加/修改/停用/2.0 五表）确认不在国临版 3.0 内，疑为医保版编码或原文错码；`ICD-9-CM-3:49.7905/7906` 的 `7906` 段则是解析正则把原文缩写拆成独立编码所致，**属已确认的解析缺陷，本轮如实记录而不静默修补**（修补需重跑建图，影响 v0.4 既有快照）。
- **体系级定向验证（`evaluation/active_learning_report.json` → `system_probes`）**：两张表各造 25 条"图外表内真实新码" + 类目改写伪码独立测试。现行默认下两体系真实新码误伤均 **0/25**；关值校验 + tail_rarity 则 **25/25** 全误伤——证明手术码表同样能替代结构代理。伪码判出 ICD-10 **23/24**、ICD-9-CM-3 **12/23**；后者 11 条为"改写后撞上表内合法码"（手术码 00–99 类目空间稠密，随机改位极易造出真码），该分母含义须这样标注，不能直接读作"手术码判出率仅 52%"。
- **真实错误上的实测能力（新增，边界与收益都写）**：CMeIE 真实错误样本上 AUROC 0.639（现行默认）～0.665（tail_rarity），与"按抽取器置信度升序"这一无需 ALOR 的基线 **0.647 同档**；**≤20% 小预算下总召回与基线差 ≤0.5pp——这一段没有可宣称的收益，如实写**。收益在另一层：30% 预算下现行默认 **高危加权召回 0.316 vs 基线 0.269（+4.7pp）**、tail_rarity 0.391（+12.3pp），`spurious_object` 子类召回 0.310 vs 0.191，代价是 `generic_mention` 0.451 vs 0.669 被排后。即 ALOR 的真实作用是**重排审核队列的错误构成**（把必须逐条人工判的结构类错误集中提前），不是"排序更准"。信号普查同时界定上限：这批样本零标准编码引用、置信度仅三档且对错同分布，ALOR 依赖的 U/S 信号在这两类信息上都无输入——`generic_mention` 排不出是**特征缺口**（需通用术语词典/提及信息量阈值），非排序引擎缺陷。本轮不改抽取器、不粉饰数字。
- 99.5% 仍是**合成错误设定下**的数字，不可外推真实场景（真实错误实测 AUROC 0.639 见上条）；容易类 Recall 高但仅靠"低置信度 + domain/range 规则"即可识别，三维融合对容易类增量有限；**反馈闭环只到"接口 + 诊断"这一层**——权重再估接口已实现并给出可复核的留出集增益，但因再估结果与 tail_rarity 反例冲突、且生产库无人工复核标签，**未接入在线路径**，不称"自适应学习已上线"。

- 当前状态：算法（含外接码表值校验）、评测（合成 + 真实图谱自查 + 真实抽取错误三层）、MCP 工具封装与云端部署均已完成；旧行为全部保留为开关（`code_validation=True/False`、`centrality_mode=none/tail_rarity/degree/novelty`），v0.3→现行共 5 个快照保留在 `evaluation/active_learning_report*.json`，另有真实图谱审计结果 `data/standards_audit.json` 与真实错误排序结果 `evaluation/active_learning_report_cmeie_real.json`，`docs/design.md` 已同步。CMeIE 派生样本含数据集原文，按 CC BY-NC-SA 许可不入库（`data/external/` 已列入 `.gitignore`），仓库只保留转换/评测脚本与聚合指标。

---

## 6. 知识库设计

### 6.1 双库策略

| 库 | 载体 | 职责 | 数据来源 |
|---|---|---|---|
| Nexent 知识库（向量/ES） | 本地 `clinical-pathway-2023`；云端 ES 索引 `1-681baaad...` | 语义召回，回答临床路径原文类问题 | 本地 4 份 PDF / 28 切片；云端 **235 份（11 PDF + 55 docx + 169 doc）/ 1494 切片**（2026-12-08 扩充，见 6.4） |
| 本地结构化资产库 + 图库 | `data/samples/*.json` + `data/kg/knowledge_graph.db`（SQLite） | 精确取回 `asset_id`、多跳推理、版本 diff | 由 `parse_medical_asset` / `parse_drug_label.py` / `build_graph.py` 生成 |

> 定性口径（主动给出，防"296 条太小"的误读）：**图谱=骨架层**（296 条唯一边只承担关系/编码的可判定性——多跳、对齐校验、溯源），**知识库=覆盖层**（235 文档 / 1494 切片承担原文覆盖面与引用召回）。两者职责不同，评价标尺也不同：骨架层看"判定是否严格可核"，覆盖层看"原文是否查得回"。

> 重要边界：自研 MCP 的 `hybrid_search` / `kg_multi_hop_query` 读取本地 JSON/SQLite，**看不到云端知识库里的 PDF 切片**。因此系统提示词强制规定：用户问临床路径问题时，`knowledge_base_search` 必须是第一个被调用的检索工具（见 7.3 节）。

> **扩充范围说明（重要区分，2026-12-08 更新）**：数据扩充分本体图谱与 RAG 知识库两侧，当前状态必须分开陈述：
>
> | 侧 | 扩充内容 | 状态 |
> |---|---|---|
> | 本体图谱（SQLite 图库） | v0.3 51 边 → **v0.4 344 行 / 296 条唯一边**（旧版新增 297/去重跳过 517，12-11 清理 113 行自指边后为 344），批量解析资产 4446 条（`data/samples/pathways/CP-*.json`）；语料仅 55 份 docx（`.doc` 未进图谱构建管线） | ✅ 已完成，本地 + 云端随 git（`59a7712`）同步 |
> | Nexent 知识库（RAG/ES） | **2026-12-08 经 Nexent Web 上传** 55 份 docx + 169 份 doc（`.doc` 走平台内置解析器），`clinical-pathway-2023` 达 **235 文档 / 1494 切片 / 18.7MB**（embedding：text-embedding-v4）；ES 索引实测 count=1494，与界面一致 | ✅ 已完成（详见 6.4 节，含失败件如实记录） |
>
> RAG 检索实测：ES `match` 查"口腔念珠菌病"（docx 批次病种）Top-1 命中 `口腔念珠菌病临床路径（2019年版）.docx`；查"肺良性肿瘤"（仅存在于 .doc 的病种）Top-1 命中 `肺良性肿瘤临床路径（2019年版）.doc`——docx 与平台解析的 doc 均能被 `knowledge_base_search` 查回。失败如实记录：169 份 `.doc` 中 **1 份解析失败**（`颅前窝底脑膜瘤临床路径（2019年版）.doc`，error_code 000401）；界面计 235 份 = 成功数（PG 生命周期表 delete_flag='N' 共 236 行 − 1 FAILED）；PG 中 docx 行为 56 = 本批 55 + 1 份早期样例（`原发性肝细胞癌临床路径（2019年版）.docx`）。
>
> 影响：图谱推理类工具与 `knowledge_base_search` 现均覆盖扩充数据；但自研 `hybrid_search`/`kg_multi_hop_query` 仍只读本地 JSON/SQLite，**云端知识库文档不在其数据面内**（见 6.1 重要边界与 7.3 首选工具约束）。

### 6.2 统一资产 Schema（结构化侧）

由 `parse_medical_asset` 产出，字段来自 `mcp_server/med_asset.py` 与 `docs/design.md`：

```json
{
  "asset_id": "CP-ABA95E12-S001",
  "modality": "text | table | image | mixed",
  "asset_type": "guideline_text | pathway_table | drug_label | code_system",
  "source": {"doc_id": "CP-ABA95E12", "title": "原发性肝细胞癌临床路径",
             "version": "2019", "section": "…", "locator": "段落1",
             "effective_date": "2019-12-29"},
  "content": {"text": "……"},
  "entities": [{"mention": "原发性肝细胞癌", "type": "Disease",
                "std_id": "ICD-10:C22.0", "conf": 0.95}],
  "relations": [{"head": "…", "pred": "对应标准编码", "tail": "ICD-10:C22.0"}],
  "provenance": {"quote": "……", "page": null,
                 "standard_ref": ["ICD-10:C22.0"], "source_hash": "sha256:…"},
  "ontology_version": "v0.1", "confidence": 0.92, "created_at": "…"
}
```

`asset_id` 由「来源 doc_id + 序号」生成，`doc_id` 取源文件**原始字节的 SHA-256 前 8 位**（改名重传不产生重复资产，2026-12-11 修复）；文档更新后可比对；`provenance.quote` 保留原文，是溯源演示的证据弹药。

**Schema 与实现的对应关系（如实说明，2026-12-08 更新）**：`modality: image | mixed` 与 `provenance.page` 已从预留变为**实际产出**——由新增 `mcp_server/image_asset.py`（RapidOCR + pypdf）生成：docx 内嵌图片 → `image`/`mixed` 资产（`MM-` 前缀 doc_id）、PDF 页面 → `page` 资产并携带页码；`parse_medical_asset` 已挂接该模块（`include_images=True`），纯文本 docx 的输出与挂接前**逐字节 hash 一致**（回归验证 PASS），历史样本全部保持 `text`/`table`。小样本验证数字与已知限制见第 12 章「多模态/图文处理」行。

### 6.3 本地知识库构建（v2.8.5）

1. 在 Nexent 知识库页面新建知识库 `clinical-pathway-2023`。
2. 上传 4 份临床路径 PDF，使用 Nexent 自带的解析/切片流水线完成入库（具体 chunk size / overlap 由平台默认值决定，仓库中未单独记录，**待从平台导出补录**）。
3. 入库结果：**4 份 PDF 成功、28 个切片**。
4. Agent `test1` 挂载该知识库 + MCP 工具 + 系统提示词。
5. 验证：问「肝细胞癌用奥沙利铂禁忌」→ `trace_decision_chain` 输出 3 跳决策链（overall_conf 0.97、traceable=true）。

### 6.4 云端知识库构建（v2.9.0）

1. 云端数据目录 `/root/ICT/data/raw/clinical-pathways/` 放置 **11 份 2023 版骨科临床路径 PDF**（含「三踝骨折切开复位内固定术」路径），作为初始入库（147 切片基线）。
2. **2026-12-08 经 Nexent Web 界面扩充**：上传 55 份 2019 版临床路径 docx + 169 份 .doc，知识库 `clinical-pathway-2023` 现为 **235 份文档 / 1494 个切片 / 18.7MB**（embedding 模型 text-embedding-v4）；ES 索引 `1-681baaad...` 实测 count=1494，与界面一致。`.doc` 走 **Nexent 平台内置解析器**入库（自研离线管线仍只支持 `.docx`，图谱 v0.4 语料也只用了 55 份 docx）。
3. Embedding 配置注意 `base_url` 必须带 `/embeddings`（见 3.2 节）。
4. Agent `test1`（agent_id=5）挂载 `knowledge_base_search` + 10 个自研工具 + 约 1,208 字系统提示词。
5. 验证：三踝骨折编码问答，答案与官方 PDF 原文核对一致（见 8.1 节，该实测发生在 147 切片基线期，扩充后原路径可检索性不受影响）。
6. **失败与差异如实记录（2026-12-08 核对）**：169 份 `.doc` 中 **1 份平台解析失败**（`颅前窝底脑膜瘤临床路径（2019年版）.doc`，error_code 000401），其余 168 份成功；界面显示 235 份为成功数（PG 生命周期表有效行 236 = 235 + 1 FAILED）；PG 中 `.docx` 行共 56 = 本批 55 + 1 份早期样例（`原发性肝细胞癌临床路径（2019年版）.docx`，即 `data/raw/pathways/` 内那份）。检索实测见 6.1 节。

### 6.5 切片 metadata 设计

- 设计目标（`docs/design.md` 第 4、9 章）：每个切片携带 `asset_id / std_id / source / version`，使结论可点回原文。
- 当前实现状态：云端案例证据片段的 `asset_id` 为 `a1`（平台切片标识），原文引用来自官方 PDF；`design.md` 中规划的「把结构化资产 JSON 连同 metadata 一起入库」尚未在云端全量执行（**待补**）。本文如实区分设计目标与已落地状态。

### 6.6 检索优先级策略

```
用户问题（临床路径相关）
  → ① knowledge_base_search（Nexent ES，必须首选）
  → ② kg_multi_hop_query（图关系补全，max_hops 默认 3）
  → ③ hybrid_search（本地资产片段补充）
  → ④ align_to_standard（标准编码校验）
  → 证据三要素齐全 → 结论 + 决策链
```

### 6.7 本地/云端知识库对照

| 维度 | 本地 v2.8.5 | 云端 v2.9.0 |
|---|---|---|
| 知识库标识 | `clinical-pathway-2023` | ES 索引 `1-681baaad...` |
| 文档数 | 4（PDF） | **235**（11 PDF + 55 docx + 169 doc；另有 1 份 .doc 解析失败，见 6.4） |
| 切片数 | 28 | **1494**（2026-12-08 由 147 扩充，ES count 实测核对） |
| 验证案例 | 奥沙利铂禁忌（3 跳，conf 0.97） | 三踝骨折 ICD 编码（PASS，原文一致）；扩充后抽测「口腔念珠菌病」(docx) / 「肺良性肿瘤」(doc) Top-1 均命中 |
| MCP 访问地址 | `host.docker.internal:8000` | `172.18.0.1:8000` |
| v0.4 扩充的 55 份 docx | 未入库 | ✅ 已入库（2026-12-08 平台上传；169 份 .doc 同批入库，见 6.1/6.4） |

---

## 7. 系统提示词设计

### 7.1 设计目标

让 LLM 在 Nexent AgentOS 中按「检索-推理双驱动」协议工作，并把幻觉风险压到最低：先检索、后推理、证据齐全才结论。

### 7.2 提示词结构（源自 `docs/agent_system_prompt.md`）

| 模块 | 设计意图 |
|---|---|
| 角色声明 | 「医疗临床路径资产认知智能体」，限定领域为临床路径与用药问题 |
| 工具清单与分类 | 明确区分【检索驱动工具】与【推理驱动工具】，并标注 `knowledge_base_search` 为**首选** |
| 回答协议（5 条） | ①先检索知识库 ②检查证据三要素 ③证据不足换词/增跳 ④固定答案结构（结论→决策依据→决策链 JSON）⑤严禁无证据结论 |
| 回答风格 | 专业、简洁、可溯源；保留 ICD/ATC 编码；每个结论能点回 `asset_id` |
| 示例 | 以「肝细胞癌患者用奥沙利铂有哪些禁忌」演示完整调用流程 |

答案结构的强制格式：

```
[简短结论 2-4 句]

决策依据：
[实体] --关系--> [目标]（依据：asset_id，原文："..."）
...

[调用 trace_decision_chain 输出结构化决策链 JSON]
```

### 7.3 关键设计决策与迭代

1. **首选工具声明（云端踩坑后加入）**：自研 MCP 工具读本地 JSON，不含云端知识库文档。若提示词不强制 `knowledge_base_search` 优先，Agent 会只调自研工具并回答「未找到证据」。对应提交 `383827f`（`feat: 提示词加入 knowledge_base_search 为首选检索工具`）。
2. **工具数与挂载方式**：至少勾选 4 个核心工具（`kg_multi_hop_query`、`hybrid_search`、`align_to_standard`、`trace_decision_chain`）；云端实际挂载 `knowledge_base_search` + 10 个自研工具。
3. **Skill frontmatter 兼容**：cloud v2.9.0 不识别旧字段，改为 `allowed-tools`（提交 `c819717`）。
4. **禁止无证据结论**：检索不到时明确说「知识库中未找到相关证据」，不允许模型自由发挥。

> 提示词全文见 `docs/agent_system_prompt.md`；该文件可直接复制到 Nexent Agent 配置的「系统提示词」框。

---

## 8. 典型交互示例

### 8.1 案例 A（云端端到端）：三踝骨折切开复位内固定术的 ICD 编码

**问题**：三踝骨折切开复位内固定术的适用对象有哪些 ICD-10 编码？

**工具链**：`knowledge_base_search`（147 切片 ES 知识库）→ `trace_decision_chain`（结构化决策链）。

**Agent 回答**（实证原文，`data/evidence/cloud_qa_success.json`）：

> 三踝骨折（ICD-10：S82.801）、开放性三踝骨折（ICD-10：S82.811），第一诊断，拟行三踝骨折切开复位内固定术（ICD-9-CM-3：79.36）

**证据**：

- `asset_id`: `a1`
- 原文引用：「适用对象：第一诊断为：三踝骨折（ICD:S82.801）；开放性三踝骨折（ICD:S82.811）。拟行三踝骨折切开复位内固定术（ICD-9-CM-3：79.36）。」
- 准确性核对：与卫健委官方 PDF 原文一致（S82.801 / S82.811 / 79.36）。
- 结论：`PASS — 云端端到端检索-推理-溯源链路验证成功`（2026-12-06）。

【截图 A】以 2026-12-07 云端文字实录替代（见下方执行过程），界面截图由 8.4 节 D 图（云端端到端实测 `docs/screenshots/D_version_diff.png`）佐证。

> **替代实证材料**：以下文字实录取自新云端服务器（`【云端IP，见内部文档】`，移动+电信双线路，部署有最新 ALOR MCP 集成的 Nexent v2.9.0）上的 Agent `test1_1206success`，比原计划的奥沙利铂案例更能体现「并行检索 + 标准对齐 + 决策链溯源」三件套的完整链路。

**用户提问**：
> 三踝骨折切开复位内固定术的适用对象 ICD-10 编码是什么？

**Agent 执行过程**（工具轨迹）：

1. **并行调用**（`parallel_executor`）：
   - `knowledge_base_search(query="三踝骨折 切开复位内固定术 适用对象 ICD-10", index_names=["clinical-pathway-2023"])`
   - `align_to_standard(mention="三踝骨折", entity_type="Disease", top_k=5)`
   - `align_to_standard(mention="三踝骨折切开复位内固定术", entity_type="Procedure", top_k=5)`
2. **知识库命中** `asset_id=a1`，原文：
   > 「适用对象：第一诊断为：三踝骨折（ICD:S82.801）；开放性三踝骨折（ICD:S82.811）。拟行三踝骨折切开复位内固定术（ICD-9-CM-3：79.36）。」
   >
   > ——《三踝骨折切开复位内固定术加速康复临床路径（2023年版）》
3. **调用** `trace_decision_chain(question, reasoning_trace_json)` 生成结构化决策链。

**Agent 最终回答**：

三踝骨折切开复位内固定术适用对象 ICD-10 编码：

| 诊断 | ICD-10 编码 |
|---|---|
| 三踝骨折 | `S82.801` |
| 开放性三踝骨折 | `S82.811` |
| 对应手术操作 | ICD-9-CM-3: `79.36` |

**决策依据（可溯源）**：

- `[三踝骨折] --第一诊断--> [ICD-10: S82.801]`，依据：`asset_id=a1` 原文引用（同上）
- `[开放性三踝骨折] --第一诊断--> [ICD-10: S82.811]`，依据同上

**验证要点**：回答中的三个编码与卫健委官方临床路径 PDF 原文完全一致；`knowledge_base_search` 优先命中云端 147 切片知识库，`align_to_standard` 与国标表（35,862 行）交叉对齐，`trace_decision_chain` 输出的每一跳都绑定了 `evidence_ref`，符合 7.3 节「禁止无证据结论」的系统提示词约束。本案例作为云端端到端「检索-推理-溯源」链路验证的实证材料（2026-12-07，新云端实测）。

### 8.2 案例 B（本地）：奥沙利铂禁忌人群 3 跳决策链

**问题**：肝细胞癌患者用奥沙利铂时有哪些禁忌人群？

**决策链**（`data/evidence/oxaliplatin_contraindication_chain.json`）：

| 跳 | 实体 | 关系 | 目标 | 证据 | 标准编码 | conf |
|---|---|---|---|---|---|---|
| 1 | 奥沙利铂 | 禁忌人群 | 铂类过敏者 | `DRUG-OXALI-S005`「已知对奥沙利铂或其它铂类化合物过敏者」 | ATC:L01XA03 | 1.0 |
| 2 | 奥沙利铂 | 禁忌人群 | 哺乳期妇女 | `DRUG-OXALI-S005`「哺乳期妇女」 | ATC:L01XA03 | 1.0 |
| 3 | 奥沙利铂 | 剂量限制/慎用 | 严重肾功能受损者 | `DRUG-OXALI-S004`「起始剂量降至 65mg/m²」 | ATC:L01XA03 | 0.9 |

`num_hops=3`，`overall_conf=0.97`，`traceable=true`。

【截图 B】✅ 已补：`docs/screenshots/B_decision_chain.png`——本地 Nexent 决策链输出截图。

### 8.3 案例 C：跨文档多跳（临床路径 + 药品说明书）

**问题**：肝细胞癌患者用奥沙利铂时有哪些禁忌人群？（跨文档路径验证）

**链路**（`data/evidence/cross_document_decision_chain.json`）：

1. `原发性肝细胞癌 --推荐用药--> 奥沙利铂`，证据 `CP-ABA95E12-S020`「FOLFOX4方案：奥沙利铂85mg/m² 每2周重复一次」，编码 `ICD-10:C22.0` / `ATC:L01XA03`，conf 0.9。
2. `奥沙利铂 --药物类别--> ATC:L01XA03`，证据 `DRUG-OXALI-S001`（说明书药品标识），conf 0.9。

`num_hops=2`，`overall_conf=0.9`，`cross_document=true`，跨两份文档：`原发性肝细胞癌临床路径（2019）` + `注射用奥沙利铂说明书（2022）`。

【截图 C】✅ 已补：`docs/screenshots/C_multi_hop.png`——`kg_multi_hop_query` 跨文档路径截图。

### 8.4 案例 D：本体进化演示

`data/kg/graph_report.json` 记录：

- 来源资产 390 条，抽取三元组 54 条；
- `v0.1` 自动入库 9 条 → `v0.2` 人工审核后累计 17 条 → `v0.3` 跨文档桥接后累计 22 条 → `v0.4` 临床路径扩充后累计 296 条（自指边清理后口径）；
- `v0.1 → v0.2` 进化 diff：**新增 8 条、删除 0 条**；
- 344 行（296 条唯一边）按关系分布：`对应标准编码` 179、`需检查` 62、`是实体` 60、`推荐手术` 28、`推荐用药` 7、`禁忌人群` 6、`药物类别` 2。

【截图 D】✅ 已补：`docs/screenshots/D_version_diff.png`——云端端到端实测（2026-12-14）：`ontology_version_diff` v0.3→v0.4 新增 **274** 条、删除 0、累积式语义，`ontology_status` 图库统计 **344** 条边 + 谓词分布表 + 版本进化总结。

### 8.5 截图清单（2026-12-14 全部补齐）

| 编号 | 截图内容 | 状态 |
|---|---|---|
| A | 云端三踝骨折问答（含回答与工具轨迹） | ✅ 已用文字实录替代（见 8.1 节，2026-12-07 新云端实测） |
| B | 本地奥沙利铂禁忌决策链 JSON | ✅ `docs/screenshots/B_decision_chain.png`（2026-12-14） |
| C | 跨文档多跳路径 | ✅ `docs/screenshots/C_multi_hop.png`（2026-12-14） |
| D | 本体版本 diff / 图库统计 | ✅ `docs/screenshots/D_version_diff.png`（云端 344/296/274 新口径实测，2026-12-14） |
| E | MCP 服务注册与工具列表 | ✅ 见 4.6 节截图 `docs/screenshots/mcp_tools_11_11.png`（11/11 工具，含新增 `review_ontology_candidates`） |
| F | Agent 配置页（模型/工具/知识库/提示词） | ✅ `docs/screenshots/F_agent_config.png`（2026-12-14） |

云端界面：`http://【云端IP，见内部文档】:8800`。

---

## 9. 部署说明

### 9.1 环境对照

| 维度 | 本地（开发机） | 云端（华为云主机） |
|---|---|---|
| Nexent 版本 | v2.8.5 | v2.9.0 |
| Web 地址 | `http://localhost:3000` | `http://【云端IP，见内部文档】:8800` |
| 源码/仓库 | `/mnt/data/ML/nexent`；仓库 `/mnt/data/ML/比赛 /ICT` | `/root/ICT`（含 .git） |
| Docker 数据 | E 盘 ext4 镜像 `/mnt/linuxE/nexent-docker.img`，挂 `/mnt/docker-data`（根分区仅 5.2G） | 平台默认 |
| venv | `/mnt/data/ML/venvs/nexent-mcp`（fastmcp 4.2.5） | `/root/venvs/nexent-mcp`（fastmcp 4.1.8） |
| MCP 常驻方式 | 手动启动 SSE 8000 | systemd `medasset-mcp` |
| 容器访问 MCP | `http://host.docker.internal:8000/sse` | `http://172.18.0.1:8000/sse`（无 host.docker.internal 映射） |
| 数据库操作 | 平台界面 | `docker exec nexent-postgresql psql -U root -d nexent`，改完必须 `docker restart nexent-config` |
| 账号 | 超管 `suadmin@nexent.com`（密码见 `agent.md`，提交时勿公开） | 超管 + 成员 `mem1`/`mem2`（均为 ADMIN；密码见 `agent.md`） |

### 9.2 本地部署步骤

1. 机器重启后先恢复平台：`bash /mnt/data/ML/start-nexent.sh`（sudo 挂盘 + 重启 Docker）。
2. 日常按需控制容器：`bash /mnt/data/ML/nexent-lite.sh {stop|lite|full|parse|status}`。`stop` 秒级释放约 7G 内存；`lite` 启 7 个核心容器；`full` 启全部 10 个。
3. 内存优化已落地：ES 堆 512m、DP_PARSE 进程/线程各 1、`RAY_ACTOR_NUM_CPUS=1`、`DP_PART_PROCESSOR_COUNT=4`（防 Ray CPU=0 导致解析卡死）。
4. 启动 MCP：`cd 仓库 && /mnt/data/ML/venvs/nexent-mcp/bin/python mcp_server/server.py`（SSE 8000）。
5. Nexent 中注册 MCP：Agent 开发页 → 工具 → MCP Configuration → 填名称与 URL → 连通性校验 → 勾选工具。
6. 新建知识库 `clinical-pathway-2023` 并上传 4 份 PDF（28 切片）。
7. 新建 Agent `test1`，挂载工具 + 知识库，粘贴 `docs/agent_system_prompt.md` 中的系统提示词并保存。
8. 验证：问答「肝细胞癌用奥沙利铂禁忌」并检查决策链。

### 9.3 云端部署步骤

1. SSH 连接：`root@【云端IP】 -p 【SSH端口，见内部文档】`（使用 paramiko，密码见 `agent.md`；无 sshpass）。
2. 仓库位于 `/root/ICT`，venv 位于 `/root/venvs/nexent-mcp`；MCP 服务由 systemd 管理：`systemctl status medasset-mcp`。
3. 上传 11 份骨科 PDF 至 `/root/ICT/data/raw/clinical-pathways/`，在 Nexent 知识库页面入库，基线 147 切片（索引 `1-681baaad...`）；2026-12-08 再经 Web 界面上传 55 docx + 169 doc 扩充至 235 文档 / 1494 切片（见 6.4）。
4. **Agent 必须通过界面新建**（`test1`，agent_id=5）；随后用 SQL 绑定工具与系统提示词，改完执行 `docker restart nexent-config`。
5. 配置对两个租户都写入：真实租户 `【真实租户ID，见内部文档】` 与占位租户 `tenant_id`。
6. 确认 `mem1` / `mem2` 为 ADMIN，否则看不到 Agent 创建入口。
7. 验证：三踝骨折编码问答（见 8.1）并检查证据与官方 PDF 一致。

### 9.4 v2.9.0 关键坑与规避

| 问题 | 规避方式 |
|---|---|
| 所有 API 经 gateway 双层鉴权（`x-nexent-identity` JWT），直接调 API Automation 困难 | 配模型/MCP/Agent 改为直接写 PG（`nexent-postgresql`，库 `nexent`），改完 `docker restart nexent-config` |
| Embedding `base_url` 不带 `/embeddings` 导致 404 | v2.9.0 必须显式补齐（v2.8.5 会自动补） |
| 自研 MCP 工具看不到云端知识库文档，Agent 答「未找到证据」 | 系统提示词强制 `knowledge_base_search` 为首选检索工具 |
| 直接写库建的 Agent 缺 v2.9.0 新字段（`version_no`/`is_main_agent`/`agent_origin` 等 NOT NULL、jsonb 为 NULL），前端「加载失败」 | Agent 必须界面新建，再用 SQL 绑工具/改提示词 |
| 容器内无法访问 `host.docker.internal` | 云端 MCP URL 用 `http://172.18.0.1:8000/sse` |
| Skill frontmatter 字段不兼容 | 使用 `allowed-tools`（已同步云端 skills 目录） |

### 9.5 复现验证命令

```bash
# 本地：离线工具验证（不依赖 Nexent）
cd "/mnt/data/ML/比赛 /ICT"
/mnt/data/ML/venvs/nexent-mcp/bin/python mcp_server/build_graph.py --reset
/mnt/data/ML/venvs/nexent-mcp/bin/python evaluation/verify_mcp_tools.py
/mnt/data/ML/venvs/nexent-mcp/bin/python evaluation/verify_standards.py

# 云端
systemctl status medasset-mcp
docker restart nexent-config
docker exec nexent-postgresql psql -U root -d nexent
```

> 仓库中的代码已改为可移植（路径基于 `__file__`），内置 ICD 国标表与 docx 样本，本地/云端均可独立复现 15/15 验证。

---

## 10. 调试迭代经验

1. **先跑离线验证再上平台**：`evaluation/verify_mcp_tools.py` 直接调实现函数，能在没有 Nexent 的情况下定位工具层问题；15/15 通过后再做平台挂载。
2. **知识库与自研工具的数据边界**：这是云端第一次端到端失败的根因——自研工具读本地 JSON，不含 PDF 切片。修复方式是把 `knowledge_base_search` 写进提示词并被强制首选（提交 `383827f`）。
3. **v2.9.0 Agent 不能写库创建**：新字段 NOT NULL 导致前端加载失败，必须界面新建（见 9.4）。
4. **改库必重启**：`nexent-config` 缓存配置，SQL 修改后不重启不生效。
5. **Embedding URL 后缀差异**：v2.8.5 与 v2.9.0 行为不同，云端需显式 `/embeddings`。
6. **容器网络差异**：本地 `host.docker.internal`，云端 `172.18.0.1`，MCP URL 不能照抄。
7. **Ray CPU=0 解析卡死**：通过 `RAY_ACTOR_NUM_CPUS=1` 与 `DP_PART_PROCESSOR_COUNT=4` 规避。
8. **文本证据可移植性**：`data/raw/` 内置 docx 样本、`data/standards/` 内置 ICD 国标表，保证换机器仍可复现。
9. **.doc 处理**：自研离线管线至今仅支持 `.docx`（`.doc` 需 LibreOffice 转换，环境未装）；云端知识库的 169 份 `.doc` 改走 **Nexent 平台内置解析器**入库（2026-12-08，1 份失败，见 6.4）；图谱 v0.4 语料仍只用 55 份 `.docx` 与 11 份云端 PDF。
10. **Skill 字段兼容**：云端 frontmatter 用 `allowed-tools`（提交 `c819717`），避免 Skill 不生效。

---

## 11. 需同步提交的文件与说明

> 官方模板要求：完整代码须作为单独附件一并打包上传。以下为建议随本文提交的文件清单。

| 路径 | 类型 | 说明 / 提交建议 |
|---|---|---|
| `docs/nexent_agent_design.md` | 文档 | 本文，第二份交付物基础稿 |
| `docs/design.md` | 文档 | 第一份交付物：14 章整体技术设计方案 |
| `docs/agent_system_prompt.md` | 配置 | Agent 系统提示词全文，可直接粘贴到 Nexent |
| `mcp_server/server.py` | 代码 | FastMCP Server：8 主工具 + 2 辅助工具 |
| `mcp_server/med_asset.py` | 代码 | 文档→统一资产 JSON 解析器 |
| `mcp_server/ontology.py` | 代码 | 种子本体 + SQLite 图库 + 多跳/diff |
| `mcp_server/build_graph.py` | 代码 | 从 5 份样例构建 v0.1→v0.3 图库 |
| `mcp_server/parse_drug_label.py` | 代码 | 药品说明书→资产，形成跨文档桥 |
| `mcp_server/README.md` | 文档 | MCP 服务启动与挂载说明 |
| `skills/*/SKILL.md` | 配置 | 4 个可复用 Skill 模板（含 `allowed-tools`） |
| `data/kg/seed_ontology.json` | JSON | 种子本体骨架（类/关系/标准体系） |
| `data/kg/knowledge_graph.db` | 数据库 | **344 条三元组 / 296 条唯一边**（v0.1→v0.4 四版本）的 SQLite 图库（可点击溯源） |
| `data/kg/graph_report.json` | JSON | 图库构建、版本 diff 与自指边清理注记报告（cleanup_note） |
| `data/samples/*.json` | JSON | 7 份资产样本 + 标准对齐校验结果 |
| `data/evidence/*.json` / `*.txt` | 证据 | 云端问答成功案例、决策链、MCP 调用日志 |
| `data/evaluation_report.json` | JSON | 工具验证 15/15 报告（含 `review_ontology_candidates` 项与契约反向断言，2026-12-11 复跑） |
| `evaluation/verify_mcp_tools.py` / `verify_standards.py` | 代码 | 离线验证脚本 |
| `mcp_server/active_learning_review.py` | 代码 | ALOR 审核优先级排序算法（现行默认权重 0.5/0/0.5，C 维默认 disabled + S 维外接码表值校验；tail_rarity/degree/novelty 保留为对照模式；见 5.5 节） |
| `mcp_server/std_codebook.py` | 代码 | 外接标准码表查询模块（纯 stdlib 解析国标 ICD-10 表 35,862 条 + ICD-9-CM-3 国家临床版3.0 表 13,688 条，双向前缀匹配、斜杠并列多码逐段判定；ATC 无官方表 → uncovered 不惩罚；值校验数据底座） |
| `evaluation/audit_std_codes.py` | 代码 | 真实图谱全量标准码审计（非合成注入，输出 `data/standards_audit.json`；全库 344 行自查 134 valid/6 invalid/1 uncovered，与 v0.4 快照口径结论一致） |
| `evaluation/eval_active_learning.py` | 代码 | ALOR 评测脚本（合成错误注入 + **表内真实新码反例探针** + 分层/消融/权重敏感性/值校验开关对照 + Top-20% 对比随机基线，`PYTHONHASHSEED=0` 可复现） |
| `evaluation/analyze_c_component.py` | 代码 | C 分量失效根因分析（错误/正常三元组度数分布对比） |
| `evaluation/active_learning_report.json` | JSON | ALOR 现行主报告（默认 0.5/0/0.5 + 值校验：总体 99.5% / fake_code 49/50 / 全新正确码误报 0/100；含 tail_rarity、degree 等对照配置与值校验开关对照） |
| `evaluation/active_learning_report_v04_preC_baseline.json` / `evaluation/active_learning_report_v04_tail_rarity_snapshot.json` | JSON | 演进快照：C=degree（总体 71.5%）与 C=tail_rarity（99.0%、探针误报 100/100 反例）两阶段证据，保留作过程诚实材料 |
| `evaluation/eval_real_errors_cmeie.py` | 代码 | **真实抽取错误**排序评测（外部 CMeIE 714 条：错 653/对 61；以 AUROC 为主指标 + Top-5/10/20/30% 预算阶梯 + 按错误子类分层召回 + 高危加权召回 + 置信度/随机/全标可疑三基线与逐档 head-to-head，`PYTHONHASHSEED=0`） |
| `evaluation/active_learning_report_cmeie_real.json` | JSON | 真实错误评测结果（现行默认 AUROC 0.639、tail_rarity 0.665、抽取器置信度基线 0.647 同档；`head_to_head_vs_confidence` 给出逐档差值：30% 预算高危加权召回 +4.7pp / tail_rarity +12.3pp；含信号普查说明值校验在该数据上无从触发，`risk_weight_assumption` 明示权重为主观假设） |
| `evaluation/cost_benefit_model.py` | 代码 | 把 ALOR 队列换算成审核工时（344 边全量/仅Top-K/分层处置三策略，含 6 条审计 invalid 的名次核对与**循环性声明**、按 CMeIE 覆盖率锚的漏检敏感性；成本假设以常量声明可改） |
| `data/cost_benefit.json` | JSON | 成本-收益聚合结果（A 17.2h / B 1.7h / C 2.56h 省 85.1%；invalid 边全命中最小预算 Top-4.4%；含 reading_guide 与 caveats，只存聚合值与边 id，不含原文） |
| `mcp_server/review_feedback.py` | 代码 | 审核标签→ALOR 权重再估（单纯形网格 66 组 × {none,tail_rarity}、样本量守卫 ≥20 且每类 ≥5、输出含默认配置同集成绩与差值；**不写库、不改在线行为**） |
| `evaluation/eval_feedback_loop.py` / `evaluation/active_learning_report_feedback_loop.json` | 代码/JSON | 闭环三段验证（生产 0 标签→拒绝；合成 Δ0.0；CMeIE 留出集中位 +0.0497 但 `deploy_recommended=False` + 自我出题效应发现） |
| `evaluation/external/` | 代码/文档 | CMeIE 数据获取与转换脚本（`download_cmeie.md`、`cmeie_to_triples.py`、`eval_extraction_on_cmeie.py`）；**派生样本本身含数据集原文，按 CC BY-NC-SA 不入库（`data/external/` 已 gitignore）** |
| `mcp_server/image_asset.py` | 代码 | 图文资产解析（RapidOCR onnxruntime 离线引擎 + pypdf；产出 image/mixed/page 模态、MM- 前缀资产；挂接 `parse_medical_asset`） |
| `evaluation/verify_image_pipeline.py` / `evaluation/build_synthetic_multimodal_samples.py` | 代码 | 图文链路专项验证（14 资产检索/准确率/回归）与中文合成样本构造 |
| `evaluation/verify_image_pipeline_zh.py` | 代码 | **中文真实图文样本**验证：位图预检 + 说明书整页人工栅格化（原文字层作精确真值）+ OCR 准确率双口径 + 检索断言 + 许可证核实；RGBA 透明缺陷已在主链路修复（`image_asset.to_rgb_array` 合成白底），脚本内那层内存合成保留为幂等防护 |
| `mcp_server/text_match.py` | 代码 | 无依赖匹配规则（`compact`/`is_cjk_ish`/`token_matches`）：`hybrid_search` 的折行救回；单独成模块是为了**能在没装 mcp 的环境里测生产代码本身** |
| `evaluation/test_main_chain_fixes.py` | 测试 | 两处主链路修复的离线单测（18 项断言，含反向断言证明旧行为确实失效；RGBA/LA/P 白底合成 + 折行命中 + 英文不跨词误报 + 无回归；不需 OCR/网络/mcp） |
| `requirements-multimodal.txt` | 依赖 | 多模态可选依赖（OCR 引擎等，未装时图文路优雅降级不影响其他工具） |
| `data/samples/mm_*.json` / `data/raw/multimodal/**` | 数据 | 图文资产样本（真实截图/扫描 + 合成）及其原始件；`data/raw/multimodal/SOURCES.md` 载明来源与许可 |
| `data/evaluation_image_pipeline_report.json` | JSON | 图文链路小规模验证报告（检索 3/3 Top-1；合成中文 100%/99.8%、真实英文 93.0%/96.6%；纯文本 docx 输出 hash 一致） |
| `data/evaluation_image_pipeline_zh_report.json` | JSON | **中文真实图文**验证聚合报告（verdict PASS；6 项 `char_recall_multiset` 均值 0.965 全过 0.85 闸门、最低 0.886；检索 3/3；含流程图"召回高/全局低"双口径与两处已知缺陷；原文片段已脱敏；✅ 2026-12-09 晚已在 Mac 用修复后主链路复跑刷新，`known_fail` 断言转为 `after_fix` 真实命中） |
| `data/raw/multimodal/real_zh/`（仅 3 个文件） | 文档/代码 | `SOURCES_zh.md`（许可证逐项核实：Apache-2.0 系上传者对封装的声明，**不覆盖第三方原文版权**）+ `fetch_zh_samples.py`（URL+SHA256，本地重取）+ `.gitignore`（原件/栅格化件/真值 JSON 一律不入库） |
| `data/samples/pathways/CP-*.json` | 数据 | v0.4 扩充：55 份临床路径 docx 批量解析资产（4446 条）+ `_manifest.json`（**本体图谱/结构化资产侧**；这 55 份原始 docx 已于 2026-12-08 上传 RAG 知识库，见 6.1） |
| `evaluation/detect_pdf_images.py` | 代码 | 零依赖 PDF 嵌入图片检测器（实测 55 份临床路径 docx 全量扫描无图后的风险管控工具，新文档源准入门禁；见第 12 章） |
| `data/raw/` 样本 | 数据 | 肝癌临床路径 docx + 奥沙利铂说明书（不提交完整原始数据压缩包） |
| `data/SOURCES.md` | 文档 | 数据来源与合规声明 |
| `README.md` / `Operations.md` / `agent.md` | 文档 | 项目说明 / 运维命令 / 交接文档（提交前删除密钥等敏感信息） |

**待补占位符**：

- 【队伍信息】学校、队名、队员姓名（≤3）、指导老师、队长电话/邮箱、团队合照、分工说明——用户尚未提供；提交时在本文与 Word 文档同一位置填写。
- 【截图 A–F】见 8.5 节，需从本地/云端 Nexent 界面截取。
- 【知识库切片参数】本地 28 / 云端 1494 切片的 chunk size / overlap 等平台参数，需从平台导出后补入 6.3 / 6.4 节。

---

## 12. 风险与后续补充

| 项 | 状态 | 说明 |
|---|---|---|
| 算法创新性（评分 25%） | ✅ **ALOR 已落地并闭环「过拟合质疑」**（11/11 工具中的 `review_ontology_candidates`）：演进链度中心性（v0.4 证伪，C-only 0.5%）→ tail_rarity（99.0%，但反例实锤对表内真实新码**误报 100/100**）→ **外接国标码表值校验接管 S 维、C 维默认关闭** | 现行默认（0.5/0/0.5 + 值校验，v0.4 344 边，10 轮）：**总体 99.5% ± 1.5%（5.0×）、容易类 100%、困难类 99.0%（编码体系错位 100% + 伪造编码值 49/50）、全新正确编码误报 0/100**——数字不再依赖"假编码不在图中"的注入机制。⚠️ 如实边界：值校验覆盖 ICD-10 + ICD-9-CM-3（两张官方国标表，共 49,550 码；ATC 仍无表 → uncovered 不惩罚）；前缀匹配语义致部分伪码放行（ICD-10 侧约 17% Z90 系，手术码侧为扩展位改写形态）；判"编码存在"不判"挂对地方"（语义错配仍需 S 规则+人工）；真实图谱自查得 6 条 invalid 边（ICD-10：H05.302/D59.001；ICD-9-CM-3：49.7905/49.7906/55.5108 + 一条解析碎片 7906）待复核；**外部真实抽取错误（CMeIE 714 条）实测 AUROC 0.639～0.665，与"按抽取器置信度排序"基线（0.647）同档；≤20% 预算总召回无收益，但 30% 预算下高危加权召回 +4.7pp（tail_rarity +12.3pp）——收益是重排审核队列的错误构成（结构类错误集中提前），非总体排序更准**（`evaluation/eval_real_errors_cmeie.py`）；99.5% 仍是合成设定数字不可外推；**反馈闭环已实现到"接口 + 离线诊断"一层**（`review_feedback.py` 标签→权重网格再估 + 样本量守卫；`eval_feedback_loop.py`：12-09 时点 0 标签拒绝出结论、12-11 试点后 53 行标签重估可运行但结论不变、合成标签 Δ0.0 仅证接口可用、CMeIE 真实标签留出集 AUROC 中位 **+0.0497**，但再估 4/4 轮选中已被反例证伪的 tail_rarity → `deploy_recommended=False`，不接在线路径；附带发现"只审队列头部"因自我出题效应无法估参）。另有 `cost_benefit_model.py` 把队列换算成工时：344 边全量逐条 **17.2h（2.15 人日）** vs 分层处置 **2.56h（省 85.1%）**，6 条审计 invalid 全部落在 **Top-4.4%** 以内（与值校验同源，属同义反复，只证链路接上）。详见 5.5 节。**12-11 人在回路试点补上真实标签证据**：40 条工作表（Top-20+随机对照 20）、39 条队内人工确认回写（gold 38 / rejected 15 行），高危组事实错误率 65% vs 随机对照 5%（约 12.4× 富集，`data/review_pilot/pilot_report.json`）；试点中一并清理旧建图逻辑产生的 95 条 code→code 自指边（348→344 行、297→296 条唯一边，残余 0，`build_graph.py` 已植入 `_recover_head` 防复发） |
| 多模态/图文处理（赛题硬性要求） | ✅ **文本/表格/图文三种模态全部有实现**；图文一路已落地并以小规模样本验证（并行分支交付），**中文真实图文样本已补齐** | 赛题要求「文本、表格、图文」统一识别。文本+表格（`med_asset.py`）早已落地；图文新增 `mcp_server/image_asset.py`：docx 内嵌图片经 RapidOCR（onnxruntime，离线）→ `image`/`mixed` 资产（MM- 前缀），PDF 页面 → `page` 资产带页码；已挂接 `parse_medical_asset`，**纯文本 docx 输出与挂接前 hash 逐字节一致**（无回归）。小规模实测（`evaluation/verify_image_pipeline.py`，14 资产）：资产检索 3/3 Top-1（hybrid_search 可查到 MM- 资产）；文字保真——合成中文样本 **100%（字符级 99.8%）**、真实英文样本 **93.0%（字符级 96.6%）**。**中文真实样本验证**（`evaluation/verify_image_pipeline_zh.py` → `data/evaluation_image_pipeline_zh_report.json`，判定 PASS）：底稿取自 HuggingFace 镜像 `SHPDRG/drug-instructions-sample-20` 与 `medical-guidelines-evidence-literature-sample-20`（4/4 文件 SHA256 与 manifest 一致），两类共 6 页/图——① 药品说明书**整页人工栅格化**（真实内容、去文字层，以原文字层作精确真值）4 页，字符级召回 0.886–1.000；②《中国脑卒中防治指导规范（2021年版）》**位图流程图** 2 张（图内文字不在文字层，只能靠 OCR），召回 0.922 / 1.000。6 项全部过 `char_recall_multiset ≥ 0.85` 闸门（均值 0.965），检索断言 3/3 通过（其中 1 条是刻意保留的 known_fail，用于暴露 `hybrid_search` 裸 substring 匹配遇 OCR 折行即查不到的集成缺陷）。同轮实测另确认两处边界，**两处已于同日在主链路修复**：① `image_asset.ocr_image` 原对带 alpha 的图直接 `convert('RGB')`，透明像素变黑致该页 OCR 全空 → 新增 `image_asset.to_rgb_array()` 先按 alpha 合成白底（RGBA/LA/P-with-transparency 全覆盖，无 alpha 路径逐像素无回归）；② `hybrid_search` 折行失效 → 抽出无依赖的 `mcp_server/text_match.py`（`token_matches`：原样匹配失败时，**仅对汉字占比 ≥1/2 的 token** 走去空白回退，英文不做以免 `edit` 命中 "record it" 这类跨词误报）。两处均由 `evaluation/test_main_chain_fixes.py` 做**离线**断言（18/18 通过，含反向断言证明旧行为确实失效、无需 OCR/网络/mcp 包）；**端到端中文复跑已完成（2026-12-09 晚，Mac `ict-mm` venv）**：入库的 zh 报告已刷新为修复后版本，总判定 PASS，`QUERIES` 中 `expect="after_fix"` 那条真实命中（裸 substring 不中、去空白回退命中，hits 0→1），6 项 OCR 召回与修复前逐项一致（均值 0.965——alpha 缺陷当时已由脚本内存补丁覆盖，前后只差检索断言）；内存补丁层按设计保留为幂等双保险。流程图页"认字但版式顺序丢失"（召回 0.922 而全局字符准确率仅 0.335）属另一层问题，未随之改变。许可与入库边界：两数据集卡片标 `apache-2.0`，但无 LICENSE 文件、manifest 无版权字段，指南原文版权归中华医学会各分会/期刊社所有——上传者的 Apache 声明**不能覆盖第三方原文著作权**，故 PDF 原件、栅格化件与 OCR 产物一律不入库（`data/raw/multimodal/real_zh/.gitignore`），仓库只保留 `fetch_zh_samples.py`（URL+SHA256）、`SOURCES_zh.md` 与**已脱敏**的聚合报告。⚠️ 其余限制如实说明：流程图**箭头与分支方向丢失**（OCR 只保文字）；OCR 引擎自报置信度偏乐观（0.97–1.00，与实测召回不完全对应）；EMF/WMF 矢量图是检测盲区；低 dpi + 不同解码路径会整段漏检（150dpi 经 pypdf 取图时该页 2 行丢失）；英文实体对齐暂空。既有数据"55 份 docx 无嵌入图片"结论不变；云端 11 份 PDF 带图检测因服务器临时不可达仍待补测 |
| 截图 | ❌ 待补 | 见 8.5 节 |
| 队伍信息 | ❌ 待补 | 见第 11 章占位符 |
| Word 文档定稿 | ⚠️ 初版已生成 | `docs/build_docx.py` 可重新生成；需补队伍信息、插入截图、核对官方模板三章结构 |
| git push | ⚠️ 主链已 push（`59a7712`，含 v0.4 扩充 + ALOR tail_rarity 改进）；2026-12-08 统一交付提交（ALOR 值校验定稿 + 图文链路 + KB 扩充文档同步）随本轮 push，最终 hash 见 `git log` | 需在 2026-12-15 截止前完成最终提交 |
| A2A 发布 | ⚠️ 规划中 | 当前验证以 Web 问答完成 |
| 用户纠错写入 Nexent 记忆 | ⚠️ 规划中 | 当前主要靠提示词 + 工具链 |

---

## 附录 A：证据文件索引

| 文件 | 内容 |
|---|---|
| `data/evidence/cloud_qa_success.json` | 云端三踝骨折编码问答成功案例（PASS） |
| `data/evidence/oxaliplatin_contraindication_chain.json` | 奥沙利铂禁忌 3 跳决策链（conf 0.97） |
| `data/evidence/cross_document_decision_chain.json` | 跨文档 2 跳决策链（conf 0.9） |
| `data/evidence/mcp_call_log.txt` | MCP 服务端/SSE 调用实证 |
| `data/kg/graph_report.json` | 390 样例资产 / v0.1→v0.4 版本 diff / 全库 344 行 / 296 条唯一边（v0.4 自指边清理后；pathway 语料 4446 资产） |
| `data/evaluation_report.json` | 15/15 工具验证结果（2026-12-11 复跑，含 ALOR 项与契约反向断言） |
| `data/evaluation_image_pipeline_report.json` | 图文链路小规模验证（14 资产；检索 3/3 Top-1；合成中文 100%/99.8%、真实英文 93.0%/96.6%；纯文本 hash 回归） |
| `data/evaluation_image_pipeline_zh_report.json` | 中文真实图文验证（PASS；说明书栅格化 4 页 + 指南位图流程图 2 张；召回均值 0.965、检索 3/3；RGBA 缺陷与折行检索缺陷均留证） |
| `data/samples/alignment_check.json` | 国标校验命中率 100% |
| `data/standards_audit.json` | 真实图谱全量码值自查（344 行 / v0.4 快照 296 边、141 引用 → 134 valid / 6 invalid / 1 uncovered，分体系计数；invalid 逐条带出处待复核） |
| `evaluation/active_learning_report_cmeie_real.json` | CMeIE 真实抽取错误排序评测（AUROC + Top-5/10/20/30% 阶梯 + 子类召回 + 高危加权 + 逐档 head-to-head；派生样本不入库） |
| `data/cost_benefit.json` | 审核成本-收益换算（344 边 A/B/C 三策略工时、6 条 invalid 名次与循环性声明、按先验错误率的漏检敏感性） |
| `data/review_pilot/`（pilot_report.json / 审核工作表.md / worklist.json） | 12-11 人在回路试点完整记录：40 条工作表、39 条决定回写、12.4× 富集、错误构成、双口径注记与自指边清理 |
| `docs/agent_system_prompt.md` | Agent 系统提示词全文 |
| `agent.md` | 跨会话交接文档（环境、账号、已完成清单、下一步） |
