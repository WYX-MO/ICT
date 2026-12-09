"""下载中文真实图文样本（药品说明书 + 指南流程图页）。

⚠ 许可证：两个 HF 数据集卡片声明 apache-2.0，但**未随附 LICENSE 文件，且 manifest 不含任何版权/
授权字段**；README 明确把"版权合规"责任推给使用者。指南原文版权归中华医学会各分会/期刊社
（如《中华神经科杂志》2019;52(12)），上传者无权再许可。因此本脚本只下载到本地测试目录，
产物被 .gitignore 忽略，**不得提交到仓库或再分发**。

用法：python data/raw/multimodal/real_zh/fetch_zh_samples.py
（国内网络访问 huggingface.co 会被 DNS 污染/超时，这里走 hf-mirror.com 镜像；文件 SHA256 与
  数据集 metadata/files_manifest.jsonl 中记录的值逐一核对过，见 EXPECT。）
"""
from __future__ import annotations

import hashlib
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
MIRROR = "https://hf-mirror.com/datasets/SHPDRG/{ds}/resolve/main/{path}"

EXPECT = {
    "drug-instructions-sample-20": [
        ("data/pdfs/国药准字H20244807.pdf",
         "ZH-drug-label_H20244807_盐酸多巴酚丁胺注射液_原文.pdf",
         "db90145af0225bc0"),
        ("data/pdfs/国药准字H20244371.pdf",
         "ZH-drug-label_H20244371_沙库巴曲缬沙坦钠片_原文.pdf",
         "a050ea70e749d7d8"),
    ],
    "medical-guidelines-evidence-literature-sample-20": [
        ("data/guidelines/中国脑卒中防治指导规范（2021年版）.pdf",
         "ZH-guideline_中国脑卒中防治指导规范2021_原文.pdf",
         "ee95575fc37543fc"),
        ("data/guidelines/中国慢性肾脏病患者高血压管理指南（2023年版）.pdf",
         "ZH-guideline_中国慢性肾脏病高血压管理指南2023_原文.pdf",
         "67776e826a36e2b5"),
    ],
}


def main() -> None:
    for ds, items in EXPECT.items():
        for remote, local, sha_prefix in items:
            url = MIRROR.format(ds=ds, path=urllib.parse.quote(remote))
            out = HERE / local
            print(f"GET {local} …", flush=True)
            urllib.request.urlretrieve(url, out)
            got = hashlib.sha256(out.read_bytes()).hexdigest()
            ok = got.startswith(sha_prefix)
            print(f"  {out.stat().st_size/1024:.0f}KB sha256={got[:16]} match={ok}")
            if not ok:
                raise SystemExit(f"SHA256 不匹配（期望前缀 {sha_prefix}）：{local}")


if __name__ == "__main__":
    main()
