# agent.md — 跨会话交接文档

> **规则：每次修改本仓库任何文件，都必须同步更新本文档的「当前状态」「已完成」「下一步」和「最后更新」。**
> 最后更新：2026-11-24 22:31

## 项目

ICT 大赛赛题 3：基于华为 ModelEngine Nexent 打造可进化决策智能体。场景选医疗，主数据源为国家临床路径数据集。

- **提交截止**：2026-12-15
- **提交范围**：初赛方案为主。文档是主交付物，代码做关键模块离线验证作为证据；演示视频和 Nexent 端到端部署后移至决赛。
- **云算力**：决赛才给。12/15 前本地不能起 Docker，只做代码级准备。

## 关键约束

- 本地根分区约 5.2GiB，无免密 sudo，不启动 Docker。E 盘 `/mnt/linuxE` 可用约 75G，数据放这里。
- Nexent v2.8.5 源码：`/mnt/data/ML/nexent`；自研 MCP venv：`/mnt/data/ML/venvs/nexent-mcp`（fastmcp 4.2.5）。未填任何 API Key，脚本里的 LLM 部分必须可插拔。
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

## 下一步（按日期）

- 11/25–11/30：按模板写提交版方案正文；补第二个资产样例；必要时补表格解析细节。
- 12/1–12/7：本体 v0.1（种子本体 + 弱监督候选 + 对齐）+ 一次进化 diff + 决策链样例，作为文档附录证据。
- 12/8–12/12：方案正文定稿、架构图、证据截图、仓库整理、代码附件打包。
- 12/13–12/14：校对、commit、push 到 origin/main。
- 12/15：提交。

## 待用户提供

- 队伍信息：学校、队名、队员姓名（≤3）、指导老师、队长电话、队长邮箱、团队合照、分工说明。
- 若不提供，先用占位符写全文，信息后补。
