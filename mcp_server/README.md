# MedAsset MCP Server — 自研工具集

## 概述
8 个自研 FastMCP 工具（+2 个辅助工具），实现医疗存量数据资产认知的完整链路：
解析 → 抽取 → 对齐 → 入库 → 检索 → 推理 → 溯源 → 审核进化。

## 启动
```bash
source /mnt/data/ML/venvs/nexent-mcp/bin/activate
python mcp_server/server.py           # SSE 传输，0.0.0.0:8000，端点 /sse
```

## 在 Nexent 中挂载
1. 进入 Agent 开发页 → 工具 → MCP 配置 → 添加 MCP 服务
2. 服务名：`med_asset_mcp`（仅字母/数字/下划线/连字符）
3. 服务 URL：`http://host.docker.internal:8000/sse`
4. 连通性校验通过 → 保存 → 勾选工具挂载到 Agent

> Nexent v2.8.5 同时支持 SSE 与 Streamable HTTP：URL 以 `/sse` 结尾自动走 SSE，以 `/mcp` 结尾走 streamable-http。

## 工具清单
| 工具 | 作用 | 关键输出 |
|---|---|---|
| `parse_medical_asset` | 文档→统一资产（文本/表格） | asset_id / provenance |
| `extract_ontology_candidates` | 弱监督抽取候选 | 实体/关系 + 证据句 + conf |
| `align_to_standard` | 对齐 ICD/ATC 标准 | std_id + 相似度 |
| `kg_upsert` | 版本化入库 | added/skipped/diff |
| `kg_multi_hop_query` | 图多跳检索 | 每跳路径 + provenance |
| `hybrid_search` | 混合检索 | 带 asset_id 的证据片段 |
| `trace_decision_chain` | 决策链溯源 | 每跳引用 + 整体置信 |
| `review_candidate` | 人在回路审核 | 触发本体版本升级 |
| `ontology_status` / `ontology_version_diff` | 图库状态 / 进化 diff | 版本对比证据 |

## 离线验证（不依赖 Nexent）
```bash
python mcp_server/build_graph.py --reset     # 从 5 份样例构建图库（v0.1→v0.2）
python evaluation/verify_mcp_tools.py        # 8/8 工具验证 → data/evaluation_report.json
```

## 证据文件
- `data/kg/graph_report.json` — 图库构建报告（381 资产/54 三元组/版本 diff）
- `data/evaluation_report.json` — 工具验证报告（8/8 通过）
- `data/kg/seed_ontology.json` — 种子本体骨架
- `data/kg/knowledge_graph.db` — SQLite 图库（可点击溯源）

## 可插拔 LLM
标准对齐与实体抽取当前用规则/词典弱监督（低资源零标注）。如需 LLM 增强，在 `align_to_standard` 中通过 OpenAI 兼容接口注入（URL/Key 走环境变量），不写死厂商。
