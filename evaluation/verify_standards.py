"""校验资产中抽取的 ICD 编码是否存在于国家标准表，输出可放入方案附录的证据。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import openpyxl


def load_codes(xlsx: Path) -> set[str]:
    wb = openpyxl.load_workbook(xlsx, read_only=True, data_only=True)
    ws = wb.active
    codes: set[str] = set()
    for row in ws.iter_rows(min_row=2, values_only=True):
        if row and row[0]:
            codes.add(str(row[0]).strip().upper())
    return codes


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--assets", default="data/samples/hcc_assets.json")
    ap.add_argument("--icd", default="/mnt/linuxE/ICT-data/standards/ICD-10-国家临床版2.0.xlsx")
    ap.add_argument("--output", default="data/samples/alignment_check.json")
    args = ap.parse_args()

    codes = load_codes(Path(args.icd))
    assets = json.loads(Path(args.assets).read_text(encoding="utf-8"))
    refs: dict[str, int] = {}
    for a in assets:
        for ref in a["provenance"]["standard_ref"]:
            if ref.startswith("ICD-10:"):
                code = ref.split(":", 1)[1].strip().upper()
                # 国家临床版带三位小数扩展（C22.0 → C22.000），做前缀匹配
                refs[code] = refs.get(code, 0) + 1

    verified = []
    for code, count in refs.items():
        # 国标临床版用三位小数扩展：C22.0 → C22.000，C22.01 → C22.010
        parts = code.split(".")
        if len(parts) == 2 and len(parts[1]) < 3:
            base = parts[0] + "." + parts[1].ljust(3, "0")
        else:
            base = code
        matched = [c for c in codes if c.startswith(base)]
        verified.append({
            "code": code, "mentions": count,
            "in_national_standard": bool(matched),
            "matched_codes": matched[:3],
        })

    report = {
        "standard_table": "国家临床版2.0诊断编码（ICD-10）",
        "standard_rows": len(codes),
        "checked_codes": len(verified),
        "verified": verified,
        "verified_rate": round(
            sum(v["in_national_standard"] for v in verified) / max(1, len(verified)), 2
        ),
    }
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"校验 {len(verified)} 个编码，命中率 {report['verified_rate']:.0%} → {out}")


if __name__ == "__main__":
    main()
