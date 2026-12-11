# 基于 Nexent 的医疗存量数据资产认知智能体

> 第十一届华为 ICT 大赛开发赛 · 赛题 3 参赛作品 · 初赛提交包已生成（Word + 提交包.zip，见下方构建命令）

## 一句话定位

以国家临床路径等权威医疗存量文档为对象，用 Nexent 构建能把异构文档转化为**可检索、可推理、可溯源**知识资产的智能体，并在低资源条件下让本体持续自我进化。

## 赛题要求对照

| 赛题要求 | 本方案作答 |
|---|---|
| 多模态异构数据统一识别/理解/资产标识 | 统一资产 Schema + 文本/表格/OCR 三路解析（图文链路已做中英文真实验证） |
| 低资源本体半自动构建 + 动态更新 + 对齐标准 | 标准即种子骨架 + 弱监督抽取 + 人在回路自举 + 版本化 diff（v0.1→v0.4 在库） |
| MCP + Skills 深度集成，"检索-推理"双驱动 | 自研 MCP 11 个工具 + 4 个 Skill 模板 + Nexent Agent 挂载 |
| 跨文档多跳推理、决策可溯源、沉淀复用 Skill | 每跳绑定 asset_id + 原文引用 + 标准编码，输出决策链 |
| 基于 Nexent 平台可运行 | 云端已部署：Agent `test1` + 知识库（235 文档 / 1494 切片，平台侧实测）+ MCP over SSE |

## 文档

- [docs/design.md](docs/design.md) — 整体设计方案（初赛提交正文，v0.4 现状同步至 2026-12-09）
- [docs/nexent_agent_design.md](docs/nexent_agent_design.md) — 智能体与平台侧设计、实现与验证记录
- [docs/agent_system_prompt.md](docs/agent_system_prompt.md) — 线上 Agent 系统提示词
- docs/screenshots/ — 平台操作截图
- Operations.md — 部署运维记录（内部文档，不进提交包）

## 复现（全部为仓库内真实命令，仓库根目录执行）

评测类脚本以 stdlib 为主；报告默认按 `PYTHONHASHSEED=0` 约定生成，复跑时建议加此前缀。

```bash
python3 evaluation/verify_standards.py         # 国标码表校验 → data/samples/alignment_check.json
python3 evaluation/eval_active_learning.py     # ALOR 合成评测（10 轮 × 20 错误）→ evaluation/active_learning_report.json
python3 evaluation/audit_std_codes.py          # 真实图谱 344 行全量审计 → data/standards_audit.json
python3 evaluation/cost_benefit_model.py       # 排序→审核工时换算 → data/cost_benefit.json
python3 evaluation/test_main_chain_fixes.py    # 主链路 RGBA/折行两处修复回归
python3 evaluation/verify_mcp_tools.py         # 11 个 MCP 工具协议 smoke（stdlib stub，无需装 fastmcp）
python3 evaluation/verify_image_pipeline.py    # 图文合成链路 → data/evaluation_image_pipeline_report.json
python3 evaluation/verify_image_pipeline_zh.py # 中文真实图文 OCR（需 requirements-multimodal.txt 的 venv）
python3 evaluation/eval_feedback_loop.py       # 标签→权重再估三段验证 → evaluation/active_learning_report_feedback_loop.json
python3 evaluation/eval_real_errors_cmeie.py   # CMeIE 真实抽取错误排序；依赖本地派生样本（CC BY-NC-SA 不入库，获取见 evaluation/external/）
python3 docs/build_docx.py                     # 生成初赛提交 Word（官方模板骨架，字节可复现）
python3 docs/build_submission.py               # 生成 提交包.zip + MANIFEST.sha256（脱敏门 + 字节可复现）
```

## 证据索引（关键数字 ↔ 机器可读文件）

| 数字 / 结论 | 出处文件 |
|---|---|
| 图谱 344 行 / 296 条唯一边（v0.1 9 / v0.2 +8 / v0.3 +5 / v0.4 +274）、4446 条解析资产 | `data/kg/knowledge_graph.db`、`data/kg/graph_report.json` |
| 国标审计 134 valid / 6 invalid / 1 uncovered（141 引用、297 边扫描） | `data/standards_audit.json` |
| ALOR 合成 99.5% ± 1.5%（5.0×）、容易 100%、困难 99.0%、fake_code 49/50、探针误报 0/100、去C+关值校验 75.0% | `evaluation/active_learning_report.json` |
| 演进快照：C=degree 71.5%、tail_rarity 99.0% 但新码反例误报 100/100 | `evaluation/active_learning_report_v04_*.json` |
| CMeIE 真实错误：AUROC 0.639/0.665 vs 置信度基线 0.647；30% 预算高危加权 +4.7pp（如实含"≤20% 无收益"段） | `evaluation/active_learning_report_cmeie_real.json` |
| 工时换算：全量 17.2h → 分层 2.56h（省 85.1%）；Top-10% 漏检敏感性 6.2/15.6/31.1 | `data/cost_benefit.json` |
| 反馈闭环：留出集中位 Δ+0.0497、`deploy_recommended=False`（12-09 时点生产库 0 标签；12-11 试点后 53 行） | `evaluation/active_learning_report_feedback_loop.json` |
| **人在回路试点（12-11）**：40 条工作表、39 条人工确认回写（gold 38 / rejected 15 行）；高危组错误率 65% vs 对照 5% = **12.4× 富集**；95 条 code→code 自指边清理（348→344 行、297→296 边，残余 0） | `data/review_pilot/pilot_report.json`、`data/kg/graph_report.json` |
| 中文真实图文：6 项 OCR 召回均值 0.965、verdict PASS（2026-12-09 Mac 复跑） | `data/evaluation_image_pipeline_zh_report.json` |
| 码表底座：ICD-10 国临版 35,862 码 + ICD-9-CM-3 国临版 13,688 码 | `data/standards/*.xlsx`、`data/SOURCES.md` |

## 目录结构

```
├── docs/           # 设计文档、Word/提交包构建脚本、截图
├── mcp_server/     # 自研 FastMCP 工具（server.py 共 11 个 @mcp.tool）
├── skills/         # 4 个可复用 Skill 模板
├── data/           # 图谱(SQLite)/样本/国标码表/评测报告/来源声明
├── evaluation/     # 评测脚本与聚合报告（JSON 入库，原始外部数据不入库）
└── requirements-multimodal.txt  # 图文链路可选依赖（OCR 栈，独立 venv）
```

## 当前状态

- [x] 方案设计定稿（两份 md + 官方模板骨架 Word）
- [x] 关键模块离线验证：资产解析 / 本体进化 / 真实图谱审计 / 真实抽取错误排序 / 工时换算
- [x] 多模态图文链路验证（英文合成 + 中文真实图文，均 PASS）
- [x] 反馈闭环做到「接口 + 离线诊断」层（未接在线路径，不称"自适应学习已上线"）
- [x] 初赛提交物生成（`docs/build_submission.py` → 提交包.zip，字节级可复现）
- [ ] 决赛：华为云部署 + 端到端演示 + 开源发布

## 合规

仅使用公开发布数据，不使用真实患者病历；所有引用保留来源，不存储隐私信息。CMeIE 派生样本含数据集原文，按 CC BY-NC-SA 许可只在本地生成、不入库；仓库保留转换/评测脚本与聚合指标。
