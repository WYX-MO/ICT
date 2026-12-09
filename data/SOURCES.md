# 数据来源与合规声明

本项目仅使用公开、可合法获取的数据，不使用真实患者病历，不存储隐私信息。

## 1. 国家临床路径数据集（主数据源）

- **发布**：国家卫生健康委员会，国卫办医函〔2019〕933 号，2019-12-29
- **内容**：19 个学科 224 个病种临床路径，每份含自然语言诊疗规范 + 按住院日拆解的路径表单，绑定 ICD-10 / ICD-9-CM-3 编码
- **官方页面**：https://www.nhc.gov.cn/yzygj/c100068/202001/30af17cccf9e4d5f98ac030a1249e636.shtml
- **下载**：见 `fetch_data.py`；本地路径 `/mnt/linuxE/ICT-data/pathways/extracted`
- **格式**：169 份 `.doc` + 55 份 `.docx`，zip 内文件名为 GBK 编码
- **用途**：多模态资产认知、跨文档多跳推理、决策链溯源的主验证数据

## 2. ICD 标准编码（标准对齐）

- **来源**：hint-lab/chinese-medical-kg 仓库 `data/` 目录
- **仓库**：https://github.com/hint-lab/chinese-medical-kg
- **文件**：国家临床版 2.0 疾病诊断编码（ICD-10）.xlsx
- **用途**：实体标准对齐的种子词典

## 2b. ICD-9-CM-3 手术操作编码（标准对齐 / 值校验）

- **发布**：国家卫生健康委员会办公厅，国卫办医函〔2020〕438 号《手术操作分类代码国家临床版 3.0》
- **官方来源**：福建省卫健委转发附件
  <https://wjw.fujian.gov.cn/jggk/csxx/yzc/gzdt_33135/202106/t20210603_5607259.htm>（附件 `P020210603549991918624.xlsx`）
- **交叉校验**：山东第二医科大学附属医院下载中心 2022-11-25 镜像
  <https://www.byfy.cn/Zlglbgs/Info/Text/Content_1406_24971.html>——两份 xlsx 主表 sheet「3.0」
  的「主要编码」集合一致（13,611 码），可判定为同一官方版本
- **入仓文件**：`data/standards/ICD-9-CM-3-国家临床版3.0.xlsx`
- **取用范围**：sheet「3.0」∪「增加」∪「修改」的「主要编码」列；「停用」不作为 valid 依据
- **用途**：ALOR S 维对 `ICD-9-CM-3:` 编码做值校验（此前该体系无官方表，一律 `uncovered` 不惩罚）

## 2c. CMeIE（仅用于评测，**不入库**）

- **是什么**：CHIP 2020 任务 2 / CBLUE 2.0 的中文医学关系抽取数据集，用于把 ALOR 的评测
  从合成注入换成抽取器**真实犯下的错误**（脚本与结论见 `evaluation/external/download_cmeie.md`）
- **许可**：CC BY-NC-SA 4.0（署名—非商业—相同方式共享）。原始文件与派生文件（gold 三元组、
  真实 TP/FP）含数据集原文，**一律不提交进仓库**，落在 `data/external/`（已列入 `.gitignore`）
- **入仓内容**：只有下载说明 + 转换/评测脚本 + **聚合指标 JSON**
  （`evaluation/active_learning_report_cmeie_real.json`，不含任何原文片段）
- **注意**：CBLUE 的 GitHub 代码仓库是 Apache-2.0，只覆盖代码不覆盖数据；网上亦有把 CMeIE
  错标为 Apache-2.0 的镜像，不采信

## 3. 合规说明

- 临床路径为官方发布的诊疗规范文件，非患者数据，不涉及个人隐私
- 所有资产单元保留 `source` 与 `provenance.quote`，可回溯原文
- 决赛开源仓库中只提交样本 JSON 与获取脚本，不提交完整原始数据压缩包
- 中文真实图文样本（`data/raw/multimodal/real_zh/`）：数据集卡片标 Apache-2.0，但无 LICENSE
  文件、且指南原文版权归中华医学会各分会/期刊社所有——上传者的声明不能覆盖第三方原文，
  故 PDF 原件、栅格化件与 OCR 文本产物均不入库（该目录自带 `.gitignore`），仓库只保留
  `fetch_zh_samples.py`（URL+SHA256）、`SOURCES_zh.md` 与脱敏聚合报告
- 例外：两份 ICD 国标码表（`data/standards/`）属于官方公开规范性附件而非患者数据，
  且 ALOR 值校验需要在云端/离线环境零依赖可复现，因此随仓库分发
