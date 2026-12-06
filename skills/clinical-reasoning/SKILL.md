---
name: clinical-reasoning
description: 检索-推理双驱动——向量检索 + 图多跳查询迭代协同，证据不足时自动补检索
version: 1.0
allowed-tools:
  - hybrid_search
  - kg_multi_hop_query
  - align_to_standard
---

# Skill: 临床推理（Clinical Reasoning）

## 触发条件
用户提出需要跨文档、多跳的医疗问题（如"某病种第3天为何用某药"）。

## 双驱动协同流
```
用户问题
  ↓ [检索驱动] hybrid_search + kg_multi_hop_query + align_to_standard
  ↓ 得到候选证据与子图
[推理驱动] LLM 在本体约束下判断：
  - 证据够 → 出结论
  - 证据不足 → 生成补检索指令（指定实体/关系/hop）→ 回到检索
  ↓ 迭代至满足或 max_hops
输出决策链 JSON + 自然语言结论
```

## 关键约束
- 每一步推理都输出结构化状态：`{step, entity, relation, target, evidence_ref, std_ref, conf}`
- 禁止无证据结论：conf 低于阈值或 evidence_ref 为空时必须补检索
- 多跳上限默认 3，防止无限循环

## 输出规范
- 自然语言结论（简短、专业）
- 决策链：每跳绑定 asset_id + 原文引用 + 标准编码
- 整体置信度

## 复用指南
这是通用"检索-推理"骨架，换知识库和本体即可迁移到任意领域问答。
