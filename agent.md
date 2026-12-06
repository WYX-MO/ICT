# agent.md — 跨会话交接文档

> **规则：每次修改本仓库任何文件，都必须同步更新本文档的「当前状态」「已完成」「下一步」和「最后更新」。**
> 最后更新：2026-12-06 23:40

## 一句话现状（新 agent 从这里开始）

项目已从"方案设计"推进到**本地+云端双环境全链路跑通、技术实证齐全、可开始写交付文档**的阶段。8 个自研 MCP 工具、本体图谱、Skill 模板、知识库、Agent 全部就位并在华为云真机验证通过。**剩余工作主要是：写第二份交付文档 + 截图 + 补算法创新（25% 评分项目前是空的）+ 队伍信息**。

---

## 项目背景

- ICT 大赛赛题 3：基于华为 ModelEngine Nexent 打造可进化决策智能体。
- 场景：医疗；主数据：国家临床路径数据集（卫健委官方）。
- **提交截止：2026-12-15。**
- 交付物两项：
  1. **开发设计文档 Word**（项目概述/整体方案/知识图谱构建/智能体构建/原始数据说明/数据处理说明）
  2. **Nexent 智能体设计说明**（Agent 完整配置细节、模型/工具/知识库信息、调用关系图、调试迭代经验、示例问答截图、json/知识库/MCP 文件说明）
- 技术评分四项各 25%：① MCP/Skill 深度集成 ② 业务价值验证 ③ **算法创新性（低资源本体半自动构建效率优势）** ④ 交互体验与能力沉淀。
- **重要认知**：赛题不是"设计 MCP 工具"，MCP 是实现手段。工具已够用，别再堆工具；得分瓶颈在③算法创新（目前空白）和交付材料。

## 官方模板硬约束

`【赛题3-模板1】...初赛阶段.docx` 结构：队伍基础信息（校名/队名/成员≤3/指导老师/电话/邮箱/合照约2M/分工300字）→ 作品简介（摘要500字/应用技术/展示截图视频链接）→ 第一章设计思路（背景/场景/**数据来源必填**/**agent设计必填**/**MCP及Skills设计必填**）→ 第二章代码说明（**完整代码须作为单独附件一并打包上传**）→ 第三章参考资料。

## git 状态

- 路径：`/mnt/data/ML/比赛 /ICT`，分支 `master`，**工作区干净**。
- HEAD：`115cfd9`（云端跨文档问答成功案例）。
- remote：`origin https://github.com/WYX-MO/ICT.git`（本地领先 origin 多个 commit，尚未 push）。
- 云端仓库：`/root/ICT`（同样 git 管理，HEAD 略滞后于本地，但核心代码一致）。

---

## 关键环境与访问方式

### 本地（开发机）
- 根分区仅 5.2G；Docker data-root 在 E 盘 ext4 镜像 `/mnt/linuxE/nexent-docker.img`，挂 `/mnt/docker-data`。
- Nexent v2.8.5 源码 `/mnt/data/ML/nexent`，Web `http://localhost:3000`，超管 `suadmin@nexent.com`/`Nexent@123`（部署前建议改）。
- **机器重启后**必须先 `bash /mnt/data/ML/start-nexent.sh`（sudo 挂盘+重启 Docker）。
- **日常按需开关容器**（不用 systemctl stop docker）：`bash /mnt/data/ML/nexent-lite.sh {stop|lite|full|parse|status}`。`stop` 秒级释放 ~7G 内存；`lite` 只启 7 个核心容器；`full` 全 10 个。
- 本地内存优化已做：ES 堆 512m、DP_PARSE 进程1/线程1、`RAY_ACTOR_NUM_CPUS=1`、`DP_PART_PROCESSOR_COUNT=4`（防 Ray CPU=0 解析卡死）。
- 自研 MCP venv：`/mnt/data/ML/venvs/nexent-mcp`（fastmcp 4.2.5 + python-docx/openpyxl）。
- MCP server 启动：`cd 仓库 && /mnt/data/ML/venvs/nexent-mcp/bin/python mcp_server/server.py`（SSE 8000）。

### 云端（华为云，已全量部署验证成功）
- SSH：`root@223.109.239.11 -p 14824`，密码 `The7teib`（paramiko 连接，无 sshpass）。
- Nexent **v2.9.0**，Web `http://223.109.239.11:8800`。
- 账号：超管 `suadmin@nexent.com`/`ICTnexent_2026!Cloud`；成员 `mem1@nexent.com`/`Mem1@ICT2026`、`mem2@nexent.com`/`Mem2@ICT2026`。
- **mem1/mem2 已提升为 ADMIN 角色**（否则看不到 Agent 创建入口；v2.9.0 的 USER 无 AGENT CREATE 权限）。
- 真实租户 ID：`f3c4e260-2060-45f8-a008-2b3ba2320610`（mem1/mem2 所属）；另有占位租户 `tenant_id`。配置往两个租户都写了。
- 云端仓库 `/root/ICT`（含 .git）；venv `/root/venvs/nexent-mcp`（fastmcp **4.1.8** —— 云端 pip 源最高版本，代码兼容）。
- MCP server systemd 常驻 `medasset-mcp`（端口 8000，`systemctl status medasset-mcp`），容器内经 `http://172.18.0.1:8000/sse` 访问（云端容器无 host.docker.internal 映射）。
- **v2.9.0 关键坑**：
  1. 所有 API 经 gateway 双层鉴权（`x-nexent-identity` JWT），直接调 API Automation 困难；配模型/MCP/Agent 用直接写 PG 数据库（库：`nexent-postgresql`，`psql -U root -d nexent`），改完 **必须 `docker restart nexent-config`** 才生效。
  2. Embedding 模型 `base_url` 必须带 `/embeddings`（v2.8.5 会自动补，v2.9.0 不会，否则 404）。
  3. 系统提示词必须把 `knowledge_base_search`（Nexent 自带、查 ES）列为**首选检索工具**；我的自研 MCP 工具（`hybrid_search`/`kg_multi_hop_query`）读本地 JSON，不含云端知识库文档——只靠它们会答"未找到证据"。
  4. 我直接写库建的 Agent 会因缺 v2.9.0 新字段（version_no/is_main_agent/agent_origin 等 NOT NULL、jsonb 字段 NULL）导致前端"加载失败"——**Agent 必须界面新建**，再用 SQL 绑工具/改提示词。

---

## 数据位置

- `/mnt/linuxE/ICT-data/`：`pathways/224个病种临床路径_2019年版.zip`（55 docx + 169 doc，按19学科）；`standards/ICD-10-国家临床版2.0.xlsx`（35,862 条）。
- 仓库内自包含样本：`data/raw/pathways/`（肝癌 docx）、`data/raw/drug_labels/`（奥沙利铂说明书）、`data/standards/`（ICD 国标表）、`data/samples/`（7 份资产 JSON）。
- 云端 PDF：`/root/ICT/data/raw/clinical-pathways/`（11 份 2023 版骨科路径）。
- 获取脚本 `data/fetch_data.py`，来源声明 `data/SOURCES.md`。
- 169 份 `.doc` 需 LibreOffice 转换（本地没有），暂不用。

---

## 已完成（实证清单）

### 代码与工具
1. `mcp_server/med_asset.py`：docx→统一资产 JSON（asset_id/modality/source/entities/relations/provenance/confidence），实测 98 资产/94 实体。
2. `mcp_server/server.py`：**8 个自研 FastMCP 工具**（parse_medical_asset/extract_ontology_candidates/align_to_standard/kg_upsert/kg_multi_hop_query/hybrid_search/trace_decision_chain/review_candidate）+ 2 辅助（ontology_status/ontology_version_diff）。SSE 8000。
3. `mcp_server/ontology.py` + `build_graph.py`：SQLite 图库，种子本体 `data/kg/seed_ontology.json`，从 5 份样例（381 资产）构建 **v0.1→v0.2→v0.3** 三版本（v0.1→v0.2 新增 8 边/删除 0 边 = 进化证据；v0.3 加药品说明书跨文档桥接边）。图库 51 边。
4. `mcp_server/parse_drug_label.py`：奥沙利铂说明书→资产，形成跨文档链。
5. 4 个 Skill 模板：`skills/{asset-cognition,ontology-evolve,clinical-reasoning,decision-audit}/SKILL.md`（frontmatter 用 `allowed-tools`，已同步云端 `/root/nexent-data/skills/asset_owner_tenant_id/`）。
6. `evaluation/verify_mcp_tools.py`：**9/9 通过** → `data/evaluation_report.json`；`evaluation/verify_standards.py` 国标校验命中率 100%。
7. 代码已改为**可移植**（路径基于 `__file__`），内置 ICD 国标表+docx 样本，本地/云端均 9/9 独立复现。

### 本地 Nexent（v2.8.5）
8. 全量部署 10 容器；知识库 `clinical-pathway-2023`（4 份 PDF 成功、28 切片）；MCP 注册 `mcpserver1`（`http://host.docker.internal:8000/sse`）；Agent `test1` 挂工具+知识库+提示词；验证"肝细胞癌用奥沙利铂禁忌"→ trace_decision_chain 3 跳决策链（conf 0.97、traceable）。

### 云端 Nexent（v2.9.0，12/6）
9. 全量部署验证成功：11 份 PDF 入库（ES 索引 `1-681baaad...` **147 切片**）；Agent `test1`（agent_id=5）已挂 `knowledge_base_search` + 10 个自研工具 + 提示词（1208 字，`docs/agent_system_prompt.md`）。
10. **端到端验证通过**：问"三踝骨折切开复位内固定术的适用对象 ICD-10 编码"→ Agent 答 S82.801/S82.811、ICD-9-CM-3:79.36，带 asset_id `a1` + 原文引用，与官方 PDF 核对一致。证据 `data/evidence/cloud_qa_success.json`。
11. 其他证据：`data/evidence/{mcp_call_log.txt, oxaliplatin_contraindication_chain.json, cross_document_decision_chain.json}`。

### 文档
12. `docs/design.md`（14 章 22KB 设计方案）；`docs/build_docx.py` 已生成 Word 初版 `第十一届华为ICT大赛-开发设计文档（赛题3）.docx`（47K，3 章+实证附录）。

---

## 当前状态总结

| 维度 | 状态 |
|---|---|
| 代码/工具 | ✅ 完成，9/9 验证 |
| 本地环境 | ✅ 全链路跑通 |
| 云端环境 | ✅ 全链路跑通（真机验证） |
| 技术实证 | ✅ 齐全（决策链/调用日志/版本 diff/问答案例） |
| Word 设计文档 | ⚠️ 初版已生成，需补队伍信息+截图+定稿 |
| 智能体说明文档（第二份交付物） | ❌ 未写 |
| 算法创新性（25% 评分） | ❌ **空白，最大得分风险** |
| 队伍信息 | ❌ 用户未提供 |
| git push 到 GitHub | ❌ 本地领先 origin 多个 commit，未 push |

---

## 下一步（按优先级）

1. **写第二份交付物**（Nexent 智能体设计说明）——Agent 配置细节/调用关系图/调试经验/示例问答截图/文件说明。可从 `docs/design.md` + `data/evidence/` 组织。
2. **补算法创新**（评分③，25%）——推荐"主动学习式本体审核"：候选价值打分（不确定性×图中心性×标准冲突度），只审 Top 20%，用实验证明同人工量下本体 F1 高于随机审。次选"跨文档冲突消解"。这是当前最大得分缺口。
3. **截图**：用户在 Nexent 界面截 4-6 张（问答含决策链、MCP 注册、Agent 配置、知识库）。云端 `http://223.109.239.11:8800`。
4. **Word 文档定稿**：补队伍信息（占位符）、插入截图、核对官方模板三章结构。
5. **commit + push** 到 `origin/main`（或 master），12/15 前完成。

## 用户待提供

- 队伍信息：学校、队名、队员姓名（≤3）、指导老师、队长电话/邮箱、团队合照、分工说明。不提供则先用占位符。

## 常用命令速查

```bash
# 本地环境
bash /mnt/data/ML/start-nexent.sh              # 机器重启后恢复
bash /mnt/data/ML/nexent-lite.sh {stop|lite|full|status}
cd "/mnt/data/ML/比赛 /ICT"
/mnt/data/ML/venvs/nexent-mcp/bin/python mcp_server/server.py       # MCP server
/mnt/data/ML/venvs/nexent-mcp/bin/python mcp_server/build_graph.py --reset
/mnt/data/ML/venvs/nexent-mcp/bin/python evaluation/verify_mcp_tools.py
/mnt/data/ML/venvs/nexent-mcp/bin/python docs/build_docx.py

# 云端（paramiko，密码 The7teib）
ssh root@223.109.239.11 -p 14824
systemctl status medasset-mcp                  # MCP 服务
docker restart nexent-config                   # 改库后必须重启
docker exec nexent-postgresql psql -U root -d nexent
```
