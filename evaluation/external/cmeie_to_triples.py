#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CMeIE -> 本项目本体格式的三元组（只保留可映射到 Disease/Drug/Exam/Operation 的关系）。

映射口径（与调研报告一致，实测全量 train/dev 复现）：
  实体类型: 疾病->Disease, 药物->Drug, 检查->Exam, 手术治疗/其他治疗->Operation
  关系:     药物治疗->推荐用药, 手术治疗->推荐手术,
            实验室/影像/辅助/组织学/内窥镜/筛查 检查->需检查
  仅当 subject_type 与 object_type 都落在上述 4 类、且 predicate 可映射时才保留。

用法：
  python evaluation/external/cmeie_to_triples.py \
      --raw-dir data/external/raw_cmeie \
      --out data/external/cmeie_gold_triples.jsonl
  # 本机无 data/external 时可直接指向已下载目录：
  python evaluation/external/cmeie_to_triples.py --raw-dir /tmp/med_dataset_probe

输入：CMeIE_{train,dev}.json（JSONL，每行一条；也兼容整体 JSON 数组）。
输出：每行一个三元组记录，字段见 to_record()。原始数据不复制、不修改。
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

# ---- 映射表（与调研结论一一对应）----
ENT_MAP = {
    "疾病": "Disease",
    "药物": "Drug",
    "检查": "Exam",
    "手术治疗": "Operation",
    "其他治疗": "Operation",
}
REL_MAP = {
    "药物治疗": "推荐用药",
    "手术治疗": "推荐手术",
    "实验室检查": "需检查",
    "影像学检查": "需检查",
    "辅助检查": "需检查",
    "组织学检查": "需检查",
    "内窥镜检查": "需检查",
    "筛查": "需检查",
}
# 实测全量口径的期望值（用于自检；不一致时打印解释，不报错）
EXPECTED = {
    "train": {"total": 9926, "per_rel": {"推荐用药": 4570, "需检查": 4433, "推荐手术": 923}},
    "dev": {"total": 2302, "per_rel": {"推荐用药": 1043, "需检查": 1063, "推荐手术": 196}},
}

# 输入文件名候选（官方名 + 本机镜像别名）
FILE_CANDIDATES = {
    "train": ["CMeIE_train.json", "CMeIE_train.jsonl", "cmeie_train_full.json", "cmeie_train.json"],
    "dev": ["CMeIE_dev.json", "CMeIE_dev.jsonl", "cmeie_dev_full.json", "cmeie_dev.json"],
}


def _obj_value(o):
    """object / object_type 可能是 {"@value": "..."} 或纯字符串。"""
    if isinstance(o, dict):
        return o.get("@value", "")
    return o if o is not None else ""


def load_records(path: Path):
    """优先按 JSONL 逐行解析；失败则回退整体 JSON 数组。返回 list[dict]。"""
    text = path.read_text(encoding="utf-8")
    # 先试 JSONL
    recs = []
    ok_jsonl = True
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            recs.append(json.loads(line))
        except Exception:
            ok_jsonl = False
            break
    if ok_jsonl and recs:
        return recs
    # 回退 JSON 数组
    data = json.loads(text)
    if isinstance(data, list):
        return data
    raise ValueError(f"无法解析 {path}：既不是 JSONL 也不是 JSON 数组")


def find_file(raw_dir: Path, split: str) -> Path:
    existing = [raw_dir / n for n in FILE_CANDIDATES[split] if (raw_dir / n).is_file()]
    if existing:
        # 多个候选（既有全量又有 500 条样本别名）时取最大文件，避免误取样本
        best = max(existing, key=lambda p: p.stat().st_size)
        if len(existing) > 1:
            sys.stderr.write(
                f"[find_file] {split} 命中多个候选，取最大: {best.name} "
                f"({best.stat().st_size} bytes)，忽略 "
                f"{[p.name for p in existing if p != best]}\n")
        return best
    raise FileNotFoundError(
        f"在 {raw_dir} 下找不到 {split} 文件，候选名：{FILE_CANDIDATES[split]}。"
        f"请先按 download_cmeie.md 下载。"
    )


def to_record(spo, text, rec_id, split):
    """把一条 CMeIE SPO 转成本体三元组记录。返回 dict 或 None（不可映射）。"""
    st = spo.get("subject_type", "")
    ot = _obj_value(spo.get("object_type", ""))
    pred = spo.get("predicate", "")
    if st not in ENT_MAP or ot not in ENT_MAP or pred not in REL_MAP:
        return None
    return {
        "head": spo.get("subject", ""),
        "pred": REL_MAP[pred],
        "tail": _obj_value(spo.get("object", "")),
        "head_type": ENT_MAP[st],
        "tail_type": ENT_MAP[ot],
        "source": "CMeIE",
        "split": split,
        "record_id": rec_id,
        "text": text,
        # 保留原始标注，便于溯源与审计
        "cmeie_subject_type": st,
        "cmeie_predicate": pred,
        "cmeie_object_type": ot,
    }


def convert_split(path: Path, split: str, out_fh):
    recs = load_records(path)
    kept = 0
    total_spo = 0
    per_rel = Counter()
    unique = set()
    for rid, rec in enumerate(recs):
        text = rec.get("text", "")
        for spo in rec.get("spo_list", []):
            total_spo += 1
            r = to_record(spo, text, rid, split)
            if r is None:
                continue
            out_fh.write(json.dumps(r, ensure_ascii=False) + "\n")
            kept += 1
            per_rel[r["pred"]] += 1
            unique.add((r["head"], r["pred"], r["tail"]))
    stats = {
        "split": split,
        "records": len(recs),
        "raw_triples": total_spo,
        "kept_triples": kept,
        "unique_triples": len(unique),
        "per_rel": dict(per_rel),
        "keep_ratio": round(kept / total_spo, 4) if total_spo else 0.0,
    }
    return stats


def main():
    ap = argparse.ArgumentParser(description="CMeIE -> 本体三元组（可映射子集）")
    ap.add_argument("--raw-dir", default="data/external/raw_cmeie",
                    help="CMeIE 原始文件目录（默认 data/external/raw_cmeie）")
    ap.add_argument("--out", default="data/external/cmeie_gold_triples.jsonl",
                    help="输出 JSONL 路径")
    ap.add_argument("--splits", default="train,dev",
                    help="逗号分隔：train,dev")
    args = ap.parse_args()

    raw_dir = Path(args.raw_dir)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    splits = [s.strip() for s in args.splits.split(",") if s.strip()]

    all_stats = []
    with out_path.open("w", encoding="utf-8") as fh:
        for split in splits:
            path = find_file(raw_dir, split)
            st = convert_split(path, split, fh)
            st["input_file"] = str(path)
            all_stats.append(st)

    print("=" * 64)
    print("CMeIE -> 本体三元组 映射统计")
    print("=" * 64)
    for st in all_stats:
        print(f"\n[{st['split']}] {st['input_file']}")
        print(f"  记录数: {st['records']}  原始三元组: {st['raw_triples']}")
        print(f"  保留三元组: {st['kept_triples']} (保留率 {st['keep_ratio']*100:.1f}%)"
              f"  去重后: {st['unique_triples']}")
        print(f"  按关系: {st['per_rel']}")
        exp = EXPECTED.get(st["split"])
        if exp:
            same = (st["kept_triples"] == exp["total"])
            flag = "一致" if same else "差异"
            print(f"  与调研报告期望(总{exp['total']})对比: {flag}"
                  + ("" if same else f"（差 {st['kept_triples'] - exp['total']:+d}；"
                     "差异来源通常是镜像切分口径不同，见 download_cmeie.md）"))
            if st["per_rel"] != exp["per_rel"]:
                print(f"    期望按关系: {exp['per_rel']}")
    print(f"\n输出: {out_path}")
    print("注意：输出是 CMeIE 的衍生数据，受 CC BY-NC-SA 4.0 约束，勿入库。")


if __name__ == "__main__":
    main()
