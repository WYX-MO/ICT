# 图文模态测试样本来源与性质说明

> 本目录只服务于「图文（image/mixed）」链路的验证，**不进入临床路径主语料**（主语料 55 docx / 11 PDF 实测零图片）。
> 采集/整理时间：2026-12-08。

## 一、真实样本（real/，3 份，公开开放获取论文 PDF）

| 文件 | 来源 | 许可 | 图片情况 | 用途 |
|---|---|---|---|---|
| `REAL_jcm-15-03917_post-ERCP-pancreatitis-pathway.pdf` | MDPI *Journal of Clinical Medicine* 15(10):3917，DOI 10.3390/jcm15103917，https://www.mdpi.com/2077-0383/15/10/3917/pdf | CC BY 4.0 | 第 2、8 页各 1 张流程图（文字节点 + 箭头） | 主力真实验证样本；第 2 页图有**人工转录真值**（同目录 `REAL_jcm-15-03917_page2_figure_gt.json`）用于准确率核算 |
| `REAL_jpm-14-00130_risk-stratified-prostate-cancer-pathways.pdf` | MDPI *Journal of Personalized Medicine* 14(2):130，DOI 10.3390/jpm14020130 | CC BY 4.0 | 6 个含图页面（风险分层路径图、ROC 曲线等），去重后 12 张位图 | 多图页面 / 数据密集型图表压力测试 |
| `REAL_genes-12-00958_hereditary-RBC-disorders-diagnostic-workflow.pdf` | MDPI *Genes* 12(7):958，DOI 10.3390/genes12070958 | CC BY 4.0 | 3 个含图页面（诊断流程、统计图、散点图） | 混合图形（流程 + 统计）样本 |

补充说明：
- 均为**英文**公开论文图。中文真实医疗扫描件未能取得——卫健委站点 WAF 拦截（412）、NCBI/Europe PMC 403、CDC 403、中华医学期刊网付费墙，时间盒内未突破。
- 论文 PDF 以 `evaluation/detect_pdf_images.py` 预检（`HAS_IMAGES`）后才纳入。

## 二、合成样本（synthetic/，**非真实数据**，仅用于链路验证）

| 文件 | 生成方式 | 内容 | 标注 |
|---|---|---|---|
| `SYNTH_合成_STEMI急诊再灌注决策流程图.docx` | `evaluation/build_synthetic_multimodal_samples.py` 用 PIL 渲染流程图 → JPEG（加轻噪声/压缩）→ python-docx 嵌入 | 中文 STEMI 急诊再灌注决策流程（15 个文字节点）+ 4 段正文 | 文件名、正文首段、图内副标题均标「合成样本」 |
| `SYNTH_合成_注射用奥沙利铂说明书扫描件.pdf` | 同上：两页 A4（150dpi）整页图像直接封装为 PDF，**无文字层**（模拟扫描件） | 中文药品说明书 8 个栏目（药品名称/成份/适应症/用法用量/禁忌/不良反应/注意事项/贮藏） | 同上，另加「本页为合成测试样本」页首说明 |
| `SYNTH_合成_STEMI流程图.png` | 同 docx 内嵌源图 | 便于目检 | — |
| `SYNTH_ground_truth.json` | 生成脚本输出 | 逐行文字真值，用于 OCR 字符准确率核算 | — |

**必须如实说明**：合成样本是数字渲染 + 轻微降质，OCR 难度显著低于真实扫描件，其准确率（≈100%）不能外推为真实扫描件水平。

## 三、缺失与局限

1. 无中文真实扫描件 / 拍照件 / 手写病历，中文 OCR 只在合成样本上验证。
2. 无印章、表格跨页、低分辨率传真件等劣化工况样本。
3. 未覆盖矢量图（EMF/WMF、PDF 矢量流程图）：`detect_pdf_images.py` 与 pypdf 均只认位图，矢量流程图会被判为 TEXT_ONLY（已知盲区，需目检兜底）。
