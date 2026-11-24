"""可复现的数据获取脚本：下载公开临床路径与标准编码到 /mnt/linuxE/ICT-data。

运行：python data/fetch_data.py --root /mnt/linuxE/ICT-data
"""

from __future__ import annotations

import argparse
import base64
import zipfile
from pathlib import Path

import requests

SOURCES = {
    "pathways": (
        "https://www.nhc.gov.cn/yzygj/c100068/202001/"
        "30af17cccf9e4d5f98ac030a1249e636/files/1733999360046_18385.zip",
        "224个病种临床路径_2019年版.zip",
    ),
}

# GitHub raw 直连不稳定，改走 API 取 base64（文件 <1MB）
ICD10_API = (
    "https://api.github.com/repos/hint-lab/chinese-medical-kg/contents/"
    "data/%E5%9B%BD%E5%AE%B6%E4%B8%B4%E5%BA%8A%E7%89%882.0%E7%96%BE%E7%97%85"
    "%E8%AF%8A%E6%96%AD%E7%BC%96%E7%A0%81%EF%BC%88ICD-10%EF%BC%89.xlsx"
)
ICD10_NAME = "ICD-10-国家临床版2.0.xlsx"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
}


def download(url: str, target: Path) -> None:
    if target.exists() and target.stat().st_size > 0:
        print(f"已存在，跳过: {target}")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(url, headers=HEADERS, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(target, "wb") as f:
            for chunk in r.iter_content(chunk_size=1 << 20):
                f.write(chunk)
    print(f"下载完成: {target} ({target.stat().st_size / 1e6:.1f} MB)")


def extract_gbk(zip_path: Path, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            try:
                name = info.filename.encode("cp437").decode("gbk")
            except UnicodeDecodeError:
                name = info.filename
            target = out_dir / name.replace("\\", "/")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "wb") as f:
                f.write(z.read(info))
    print(f"解压完成: {out_dir}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="/mnt/linuxE/ICT-data")
    args = ap.parse_args()
    root = Path(args.root)

    zip_path = root / "pathways" / SOURCES["pathways"][1]
    download(SOURCES["pathways"][0], zip_path)
    extract_gbk(zip_path, root / "pathways" / "extracted")

    icd_path = root / "standards" / ICD10_NAME
    if not icd_path.exists() or icd_path.stat().st_size == 0:
        try:
            r = requests.get(ICD10_API, headers=HEADERS, timeout=120)
            r.raise_for_status()
            icd_path.parent.mkdir(parents=True, exist_ok=True)
            icd_path.write_bytes(base64.b64decode(r.json()["content"]))
            print(f"下载完成: {icd_path} ({icd_path.stat().st_size / 1e6:.1f} MB)")
        except Exception as exc:  # 网络波动时允许只下载临床路径
            print(f"ICD 标准下载失败（可稍后重试）: {exc}")
    else:
        print(f"已存在，跳过: {icd_path}")


if __name__ == "__main__":
    main()
