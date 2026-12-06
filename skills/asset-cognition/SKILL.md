---
name: asset-cognition
description: 多模态异构文档资产认知——把临床路径/指南/说明书统一解析为带 provenance 的资产单元
version: 1.0
allowed-tools:
  - parse_medical_asset
  - hybrid_search
---

# Skill: 资产认知（Asset Cognition）

## 触发条件
用户上传医疗文档，或要求"解析/标识/认知某份文档的资产"。

## 适用行业
医疗（默认）。换解析规则与实体词典即可迁移至金融/政务/制造文档。

## 工作流
1. 调用 `parse_medical_asset(file_uri)` 解析文档
2. 检查返回的资产数组：每个单元须含 `asset_id` / `modality` / `source` / `entities` / `provenance`
3. 对关键资产调用 `hybrid_search(query)` 验证可被检索到
4. 输出资产统计（单元数、实体数、模态分布）

## 输出规范
- 资产 JSON 数组（可直接写入 Nexent 知识库 metadata）
- 一句话摘要：解析了 N 个资产单元，M 个实体，覆盖文本/表格

## 复用指南
- 换行业：替换 `med_asset.py` 中的实体词典（`EXAM_WORDS`/`DRUG_SUFFIX` 等）与 `asset_type`
- 换模态：图文文档增加 OCR 步骤，把描述写入 `content.text`，`modality` 标 `image/mixed`
