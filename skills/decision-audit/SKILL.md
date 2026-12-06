---
name: decision-audit
description: 决策可溯源与审计——把推理轨迹组装为可点击回原文的证据链
version: 1.0
allowed-tools:
  - trace_decision_chain
  - hybrid_search
---

# Skill: 决策审计（Decision Audit）

## 触发条件
"给出依据"、"审计这个决策"、"溯源"、"证据是什么"。

## 工作流
1. 接收推理轨迹（或让 Agent 重新生成）

2. 调用 `trace_decision_chain(question, reasoning_trace_json)` 组装结构化决策链
3. 对每跳的 `evidence_ref` 调用 `hybrid_search` 验证原文片段可找回
4. 输出证据表：步骤 | 实体 | 关系 | 目标 | 原文引用 | 标准编码 | 置信度

## 输出规范
- 决策链 JSON（num_hops / overall_conf / traceable）
- Markdown 证据表（可贴入交付文档）
- 每个 asset_id 可点击回原文（Nexent 知识库切片 metadata 中携带）

## 复用指南
通用"可溯源输出"骨架。任何需要审计的场景（金融风控、政务决策）都可直接复用。
