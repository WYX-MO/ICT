# CMeIE 外部评测数据：下载来源、许可证与放置约定

> 本目录只放**脚本、下载说明、许可证声明**。原始数据（CC BY-NC-SA 4.0）**不入库**，
> 下载到 `data/external/`（由用户统一加入 `.gitignore`）。派生文件（gold 三元组、
> 真实 TP/FP）同样是 CMeIE 的衍生数据，也应一并忽略。

CMeIE = **Chinese Medical Information Extraction dataset**，CHIP 2020 评测任务 2，
后并入 CBLUE 2.0 作为关系抽取子任务。语料来源为儿科与百余种常见疾病的临床实践 +
医学教材，与本项目「卫健委临床路径」的领域最接近。

---

## 1. 许可证（务必遵守）

- **数据集本体：CC BY-NC-SA 4.0**（署名—非商业性使用—相同方式共享）。
  - 允许：学术研究、竞赛评测等**非商业**用途。
  - 再分发：允许，但必须 (a) 署名原始提供方，(b) 非商业，(c) 以**相同协议**共享。
  - 因此：**不要把原始数据 commit 进本仓库**（避免与仓库自身许可冲突，也避免把
    非商业数据固化进可被再分发的仓库）。仓库只放脚本 + 本说明。
- **注意**：CBLUE 的 **GitHub 代码仓库**是 Apache-2.0，但那只覆盖代码，**不覆盖数据**。
  数据一律按 CC BY-NC-SA 4.0 处理。
- 提供方（署名时引用）：郑州大学 NLP 实验室、北京大学计算语言学教育部重点实验室、
  鹏城实验室智慧医疗课题组、哈尔滨工业大学（深圳）。论文：Guan et al., *CMeIE:
  Construction and Evaluation of Chinese Medical Information Extraction Dataset*,
  NLPCC 2020。

---

## 2. 官方下载（推荐，权威）

- 入口：阿里云天池 CBLUE 数据集页 <https://tianchi.aliyun.com/dataset/95414>
  （榜单：<https://tianchi.aliyun.com/cblue>）。
- 流程：**实名注册 → 点「申请」→ 填信息 → 同意使用条款 → 系统自动审核（通常数日内，
  官方称 ≤7 天）→ 通过后直接下载**。属于「注册后开放」，非公开直链。
- 包内文件：`CMeIE_train.json`、`CMeIE_dev.json`、`CMeIE_test.json`、
  `53_schema.jsonl`（SPO 约束表）、`example_gold.jsonl`、`example_pred.jsonl`、`README`。
- 官方划分（README 口径）：train 17,924 / dev 4,482 / test 5,602；另有 CHIP2020 评测
  口径 train 14,399 / dev 3,585 / test1 4,482 / test2 5,602。**两种口径并存，以包内
  文件行数为准。**

---

## 3. 本机实测可用的镜像（2026-12-08 验证）

本机网络实测：`huggingface.co` 与 `raw.githubusercontent.com` **超时（curl 返回 000）**；
`api.github.com` 与 `cdn.jsdelivr.net` **可用**。故走 GitHub 仓库 + jsdelivr CDN 取全量：

```bash
# 全量 train / dev（来自 GitHub 仓库 Robin-WZQ/CBLUE_CMeIE_model，经 jsdelivr）
mkdir -p data/external/raw_cmeie
curl -L -o data/external/raw_cmeie/CMeIE_train.json \
  "https://cdn.jsdelivr.net/gh/Robin-WZQ/CBLUE_CMeIE_model@master/CMeIE/CMeIE_train.json"   # 实测 14,339 行，~11.6 MB
curl -L -o data/external/raw_cmeie/CMeIE_dev.json \
  "https://cdn.jsdelivr.net/gh/Robin-WZQ/CBLUE_CMeIE_model@master/CMeIE/CMeIE_dev.json"     # 实测 3,585 行，~2.8 MB
curl -L -o data/external/raw_cmeie/schema.json \
  "https://cdn.jsdelivr.net/gh/Robin-WZQ/CBLUE_CMeIE_model@master/CMeIE/schema.json"        # 53 条 SPO 约束

# 仅格式验证用的 500 条样本（备用镜像，勿当全量）
# https://cdn.jsdelivr.net/gh/xhw205/GPLinker_torch@master/datasets/CMeIE_train.json
```

**镜像来源洁净度（如实标注）**
- 以上是**第三方镜像，非官方发布**，可能被裁剪、改写或重新切分；本仓库**不为其正确性背书**。
- 本机实测：上述 train 14,339 行 / dev 3,585 行，与 CHIP2020 评测口径（14,399 / 3,585）
  基本吻合（train 差 60 行，属镜像切分差异）。
- 曾见 HuggingFace 某些 CMeIE 镜像把许可**错标为 Apache-2.0**——**不要采信**，一律按
  CC BY-NC-SA 4.0。
- 正式提交/对外评测**建议以天池官方包为准**；镜像仅用于本机快速跑通。

---

## 4. 校验与放置

```bash
wc -l data/external/raw_cmeie/CMeIE_train.json   # 期望 ≈ 14339
wc -l data/external/raw_cmeie/CMeIE_dev.json     # 期望 ≈ 3585
```

- 数据目录：`data/external/raw_cmeie/`（**本地，待加入 `.gitignore`，不入库**）。
- 派生输出：`data/external/cmeie_gold_triples.jsonl`、
  `data/external/cmeie_real_tp_fp.jsonl`（**同样是衍生数据，一并忽略**）。
- 脚本支持 `--raw-dir` 覆盖路径；未下载时也可直接指向 `/tmp/med_dataset_probe/`
  下已有的同名/别名文件（脚本会自动识别 `cmeie_train_full.json` 等别名）。

---

## 5. 接进 ALOR 评测的完整链路（本仓库实际执行顺序）

```bash
# ① 原始 → gold 三元组（只保留本项目关系体系可映射的 4 类主语）
python3 evaluation/external/cmeie_to_triples.py --raw-dir data/external/raw_cmeie \
    --out data/external/cmeie_gold_triples.jsonl
# ② 现有弱监督抽取器只读跑原文，与 gold 比对，导出**真实** TP/FP（ALOR 候选格式）
python3 evaluation/external/eval_extraction_on_cmeie.py --split dev
# ③ 用真实错误重排 ALOR（主指标 AUROC，含置信度/随机/全标可疑三基线）
PYTHONHASHSEED=0 python3 evaluation/eval_real_errors_cmeie.py
```

2026-12-09 本机实跑结果（dev 切分，714 条：错 653 / 对 61）：现行默认 AUROC **0.639**、
`C=tail_rarity` **0.665**、抽取器置信度升序基线 **0.647**、随机 0.5；Top-10% 的 precision 97.2%
但基率即 91.5%（lift 1.06×），故不作成绩引用。聚合指标见
`evaluation/active_learning_report_cmeie_real.json`（只含数字，无任何原文片段）。
负面结果照实入库：**这批真实样本零条带标准编码引用、置信度仅三档且对错同分布，
说明值校验在真实开放数据上暂无从发力，ALOR 的真实收益明显低于合成设定。**
