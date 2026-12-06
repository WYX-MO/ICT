# agent.md — 跨会话交接文档

> **规则：每次修改本仓库任何文件，都必须同步更新本文档的「当前状态」「已完成」「下一步」和「最后更新」。**
> 最后更新：2026-12-06 23:00

## 项目

ICT 大赛赛题 3：基于华为 ModelEngine Nexent 打造可进化决策智能体。场景选医疗，主数据源为国家临床路径数据集。

- **提交截止**：2026-12-15
- **提交范围**：初赛方案为主。文档是主交付物，代码做关键模块离线验证作为证据；演示视频和 Nexent 端到端部署后移至决赛。
- **云算力**：决赛才给。12/15 前本地不能起 Docker，只做代码级准备。

## 关键约束

- **更新（11/30）**：Nexent 已本地**全量部署成功**（10 容器），Web `http://localhost:3000`。Docker data-root 迁至 E 盘 ext4 镜像 `/mnt/linuxE/nexent-docker.img`（挂 `/mnt/docker-data`）。根分区仍 5.2G，不要再往根分区放镜像。
- **内存管理（重要）**：宿主仅 15G，全开容器后可用内存只剩 1.5G。用 `bash /mnt/data/ML/nexent-lite.sh {stop|lite|full|parse|status}` 按需开关容器（`docker stop` 秒级释放 ~7G，不必 systemctl stop docker；只要不重启机器 E 盘挂载一直有效）。机器重启后才需 `bash /mnt/data/ML/start-nexent.sh`（会 sudo 挂盘+重启 Docker）。
- **模型已配**：Qwen `qwen3.7-plus`（LLM）+ `text-embedding-v4`（Embedding），百炼 OpenAI 兼容接口 `https://dashscope.aliyuncs.com/compatible-mode/v1`。Key 用户在界面配置（未入库）。内存优化：ES 堆 512m、DP_PARSE 进程 1/线程 1、RAY_ACTOR_NUM_CPUS=1、DP_PART_PROCESSOR_COUNT=4（避免 Ray CPU=0 导致解析卡死）。
- Nexent v2.8.5 源码：`/mnt/data/ML/nexent`；自研 MCP venv：`/mnt/data/ML/venvs/nexent-mcp`（fastmcp 4.2.5，已装 python-docx/openpyxl）。脚本里的 LLM 部分必须可插拔。
- 169 份 `.doc` 需 LibreOffice 转换，本地没有；初赛只用 55 份 `.docx`。
- GitHub raw 大文件直连经常超时 → 改用 GitHub API base64；甘肃卫健委镜像有反爬 JS → 用 nhc.gov.cn 官网直链；zip 内文件名为 GBK 编码。

## 仓库状态

- 路径：`/mnt/data/ML/比赛 /ICT`
- 分支：`master`（`main` 与 `origin/main` 同在 `82044a0`）
- **所有改动尚未 commit**。待提交文件：`README.md`、`agent.md`、`docs/design.md`（由原 `nexent-med-cognition-design.md` 移入）、`data/`、`mcp_server/`、`evaluation/`、官方模板 docx。

## 官方模板要求（`【赛题3-模板1】...初赛阶段.docx`）

结构：队伍基础信息（校名/队名/成员/指导老师/电话/邮箱/合照约 2M/分工 300 字）→ 作品简介（摘要 500 字、应用技术、智能体展示截图/视频/链接）→ 第一章设计思路（背景/场景/**数据来源必填**、**agent 设计必填**、**MCP 及 Skills 设计必填**）→ 第二章代码说明（**完整代码须作为单独附件一并打包上传**）→ 第三章参考资料。

## 数据位置

`/mnt/linuxE/ICT-data/`：

- `pathways/224个病种临床路径_2019年版.zip`（4.7MB，卫健委官方）
- `pathways/extracted/` — 224 份，55 `.docx` + 169 `.doc`，按 19 个学科分目录，文件名已 GBK 解码
- `standards/ICD-10-国家临床版2.0.xlsx` — 35,862 条编码→名称
- 获取脚本：`data/fetch_data.py`；来源声明：`data/SOURCES.md`

## 已完成

1. 解析官方提交模板，明确结构与硬约束（见上）。
2. 下载数据到 E 盘，写可复现获取脚本与来源声明。
3. `mcp_server/med_asset.py`：把 `.docx` 解析为统一资产 JSON（asset_id / modality / source / entities / relations / provenance / confidence）。
   ```bash
   python3 mcp_server/med_asset.py \
     --input "/mnt/linuxE/ICT-data/pathways/extracted/224个病种临床路径（2019年版）/普通外科临床路径（2019年版）/原发性肝细胞癌临床路径（2019年版）.docx" \
     --output data/samples/hcc_assets.json
   ```
   实测：98 个资产单元、94 个实体。
4. `data/samples/hcc_assets.json` — 真实样例输出（120KB）。
5. `evaluation/verify_standards.py`：校验抽取编码是否在国标表，实测 C22.0 → C22.000 命中，命中率 100%。
   ```bash
   python3 evaluation/verify_standards.py
   ```
6. 仓库骨架：`README.md`、`docs/design.md`、`data/`、`mcp_server/`、`evaluation/`。

## 已完成（11/30 更新）

7. **本地全量部署 Nexent**：10 容器，知识库 `clinical-pathway-2023`（12 份卫健委 2023 PDF 中 4 份成功，28 切片），已验证跨文档问答（三踝骨折 ICD 编码回答正确）。
8. **8 个自研 MCP 工具**：`mcp_server/server.py`（FastMCP SSE 8000），实现 parse/extract/align/upsert/multi_hop/hybrid/trace/review + 2 辅助工具，10/10 注册成功，SSE 端点验证可用。
9. **种子本体 + 图库**：`mcp_server/ontology.py`（SQLite 图库，版本化），`mcp_server/build_graph.py` 从 5 份样例（381 资产）构建 v0.1→v0.2（新增 8 边、删除 0 边 = 进化证据）。
10. **4 个 Skill 模板**：`skills/{asset-cognition,ontology-evolve,clinical-reasoning,decision-audit}/SKILL.md`。
11. **离线验证**：`evaluation/verify_mcp_tools.py` 9/9 通过 → `data/evaluation_report.json`。
12. **跨文档数据 + 推理链**：补奥沙利铂说明书（`data/raw/drug_labels/`，来源 dayi.org.cn），`parse_drug_label.py` 解析为资产；图库重建为 51 边、v0.1→v0.2→v0.3 三版本，含跨文档桥接边；跨文档决策链证据 `data/evidence/cross_document_decision_chain.json`（肝细胞癌→奥沙利铂→ATC:L01XA03）。
13. **Nexent 网络打通**：compose 全服务加 `host.docker.internal:host-gateway`，MCP 服务（SSE 8000）可被容器访问。
14. **MCP 挂载到 Nexent + 端到端验证成功**（11/30 22:20）：用户在界面注册 `mcpserver1`（URL `http://host.docker.internal:8000/sse`），10 个工具同步进工具表；Agent `test1` 配好系统提示词（docs/agent_system_prompt.md，1033 字）、挂 MCP 工具与知识库；用户在 Nexent 里问"肝细胞癌用奥沙利铂禁忌人群"，Agent 调用 `trace_decision_chain` 生成 3 跳决策链（conf 0.97，traceable）。MCP 服务日志确认 nexent-runtime(172.18.0.6)/nexent-config(172.18.0.11) 的 SSE+POST 调用。证据：`data/evidence/{mcp_call_log.txt, oxaliplatin_contraindication_chain.json, cross_document_decision_chain.json}`。

15. **迁移到华为云主机（12/6）**：云主机 `root@223.109.239.11:14824`（Ubuntu 22.04，8核/15G/133G，Nexent v2.9.0，Web 端口 8800，11 容器全 Up，无可用 GPU/NPU）。用 SFTP 把整个仓库（含 .git）上传至 `/root/ICT`，148 文件、git 历史完整（HEAD eff8f02）、工作区干净、md5 校验一致。云端是干净环境（0 模型/0 知识库/0 MCP），尚未配置。

## 云端部署进展（12/6 23:00）

- 云主机 `root@223.109.239.11:14824`，Nexent v2.9.0，Web 8800，超管 `suadmin@nexent.com` / `ICTnexent_2026!Cloud`，成员 mem1/mem2。
- 代码仓库 `/root/ICT`：148 文件 + git 历史，md5 一致，最新 commit `658da7a`。
- Python venv `/root/venvs/nexent-mcp`（fastmcp 4.1.8 + python-docx + openpyxl）；MCP server systemd 常驻 `medasset-mcp`（8000），9/9 验证通过。
- 代码已改为可移植（路径基于 `__file__`），内置 ICD 国标表 + docx 样本，本地/云端均可独立复现。
- 数据库已写入：Qwen LLM+Embedding（两租户）、MCP 服务 `med_asset_mcp`（URL `http://172.18.0.1:8000/sse`）、10 个 MCP 工具记录、Agent `med_asset_agent`（1033 字提示词 + 10 工具绑定）。
- 11 份临床路径 PDF 已上传 `/root/ICT/data/raw/clinical-pathways/`。
- **唯一待办**：云端 v2.9.0 API 有 gateway 双层鉴权，知识库上传必须界面操作（建库 + 传 PDF + 挂到 Agent）。

## 待补（交付文档用）

- 示例问答截图：在 Nexent 界面截 Agent 回答"肝细胞癌用奥沙利铂禁忌"的完整对话（含决策链）。
- MCP 注册截图、Agent 配置截图、知识库截图。
- 队伍信息（学校/队名/成员/指导老师/电话/邮箱/合照/分工）——官方模板必填。

## 下一步（按高分标准，四项 25% 全拿）

- 补多样化数据：诊疗指南 + 药品说明书 + 带图文文档（形成跨文档推理链与多模态样本）。
- 把 MCP 服务挂到 Nexent Agent（`med_asset_mcp` → `http://host.docker.internal:8000/sse`），配置 Agent 系统提示词（双驱动协议）。
- 跑通完整案例：跨文档多跳推理 + 决策链截图 + 本体进化 diff + 调试记录（实证材料）。
- 编写交付文档：Word 设计文档（6 章）+ Nexent 智能体说明（Agent 配置/调用图/调试经验/示例问答截图/文件说明）。
- 12/15 前 commit + push。**注意官方模板要求见上（数据来源必填、agent 设计必填、MCP/Skills 设计必填、完整代码单独附件）。**

## 待用户提供

- 队伍信息：学校、队名、队员姓名（≤3）、指导老师、队长电话、队长邮箱、团队合照、分工说明。
- 若不提供，先用占位符写全文，信息后补。
