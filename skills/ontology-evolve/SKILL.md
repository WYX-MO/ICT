---
name: ontology-evolve
description: 低资源本体半自动构建与持续进化——标准种子 + 弱监督候选 + 审核优先级排序 + 人在回路 + 版本 diff
version: 1.1
allowed-tools:
  - extract_ontology_candidates
  - align_to_standard
  - review_ontology_candidates
  - kg_upsert
  - review_candidate
  - ontology_version_diff
---

# Skill: 本体进化（Ontology Evolution）

## 触发条件
"构建/更新本体"、"新标准发布"、"对齐标准"、"展示本体进化"、"审核候选"。

## 核心思想
**标准不是对齐的目标，而是本体的起点。** 低资源下不从零标注，用 ICD/ATC 等标准生成种子骨架。

## 工作流（五步法）
1. **种子本体**：从标准体系生成骨架（类/关系/约束），零标注 → `data/kg/seed_ontology.json`
2. **弱监督候选**：`extract_ontology_candidates(asset_id)` 抽取候选实体/关系 + 证据句 + 置信度
3. **标准对齐**：`align_to_standard(mention, type)` 三路融合（词典/向量/规则）返回 std_id
4. **审核优先级排序**：`review_ontology_candidates(candidates_json, review_ratio=0.2)` 按不确定性×中心性×冲突度打分，选出 Top-K 供人工审核（当前为静态规则排序，无反馈闭环）
5. **审核入库**：`kg_upsert(triples, version)` 版本化入库；Top-K 候选走 `review_candidate` 人在回路
6. **进化验证**：`ontology_version_diff(v0.1, v0.2)` 展示新增/删除三元组

## 输出规范
- 本体版本 + 图库统计（三元组数、按关系分布）
- 审核优先级报告（Top-K 候选的 score/uncertainty/centrality/conflict 分项）
- 版本 diff 报告（新增 N 条、删除 0 条 = 增量进化）
- 每个候选附 evidence_ref（asset_id + 原文引用 + 标准编码）

## 复用指南
换行业只需替换种子标准（金融→行业分类代码，政务→服务事项分类），工作流不变。
