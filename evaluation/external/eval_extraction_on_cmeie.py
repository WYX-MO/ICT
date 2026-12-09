#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用本项目现有弱监督抽取器在 CMeIE 原文上跑，与 gold 比对算 P/R/F1，并导出真实 TP/FP。

设计要点（均为诚实口径，见文末注释与调研报告）：
1) 抽取器**只读调用**，不改：med_asset._entities(text, disease) + build_graph._triples_from_assets()。
2) 疾病上下文：CMeIE 临床实践语料用「疾病名@」前缀；无前缀时取该条最常见的疾病主语。
   这与生产一致（生产里疾病来自文档标题），**只提供主题疾病、不泄漏关系/宾语**。
3) gold 条件于该疾病上下文：只比较 subject==疾病上下文 且关系可映射的三元组，
   在 (pred, 归一化 tail) 层面匹配，避免多疾病句子的头错位噪声。
4) 匹配口径三档，默认 normalized：
   - exact      : 原样相等（下界）
   - normalized : NFKC+去空格/标点+小写，药物去剂型后缀（主口径，最可辩护）
   - contained  : 归一化后互相包含（上界，最宽松，会把「手术/切除术」等泛化词也算命中）
5) 真实 TP/FP 输出为 ALOR 可直接消费的候选格式：
   {head,pred,tail,head_type,tail_type,conf,std_ref,is_error,error_type,...}

用法：
  python evaluation/external/eval_extraction_on_cmeie.py --raw-dir /tmp/med_dataset_probe --split dev
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp_server"))

try:
    import med_asset  # noqa: E402
    import build_graph  # noqa: E402
except Exception as e:  # python-docx 缺失等
    sys.stderr.write(
        f"[fatal] 无法导入抽取器（{type(e).__name__}: {e}）。\n"
        "  需要 python-docx：pip install python-docx（系统 python3.9 已装）。\n"
    )
    raise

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
OUR_RELS = ("需检查", "推荐用药", "推荐手术")
REL_TAILTYPE = {"需检查": "Exam", "推荐用药": "Drug", "推荐手术": "Operation"}
GENERIC = {"手术", "检查", "切除术", "成形术", "移植术", "旁路移植术", "穿刺", "治疗", "药物"}
DRUG_SUFFIX_RE = re.compile(r"(注射液|片剂|分散片|缓释片|口服液|胶囊|颗粒|软膏|片|针)$")
PUNCT_RE = re.compile(r"[\s\-—–_（）()、,，。;；:：\.·\"'“”‘’/]")

FILE_CANDIDATES = {
    "train": ["CMeIE_train.json", "CMeIE_train.jsonl", "cmeie_train_full.json", "cmeie_train.json"],
    "dev": ["CMeIE_dev.json", "CMeIE_dev.jsonl", "cmeie_dev_full.json", "cmeie_dev.json"],
}


# ---------- 基础工具 ----------
def load_records(path: Path):
    text = path.read_text(encoding="utf-8")
    recs, ok = [], True
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            recs.append(json.loads(line))
        except Exception:
            ok = False
            break
    if ok and recs:
        return recs
    data = json.loads(text)
    if isinstance(data, list):
        return data
    raise ValueError(f"无法解析 {path}")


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
    raise FileNotFoundError(f"{raw_dir} 下找不到 {split}，候选 {FILE_CANDIDATES[split]}")


def obj_value(o):
    return o.get("@value", "") if isinstance(o, dict) else (o or "")


def disease_ctx(rec):
    t = rec.get("text", "")
    if "@" in t:
        pre = t.split("@", 1)[0].strip()
        if pre:
            return pre
    c = Counter(s.get("subject", "") for s in rec.get("spo_list", [])
                if s.get("subject_type") == "疾病")
    return c.most_common(1)[0][0] if c else ""


def norm(s, strip_suffix=False):
    s = unicodedata.normalize("NFKC", str(s)).lower()
    s = PUNCT_RE.sub("", s)
    if strip_suffix:
        s = DRUG_SUFFIX_RE.sub("", s)
    return s


def match(a, b, mode):
    if mode == "exact":
        return str(a).strip() == str(b).strip()
    if mode == "normalized":
        return norm(a) == norm(b) or norm(a, True) == norm(b, True)
    if mode == "contained":
        xa, xb = norm(a, True), norm(b, True)
        return bool(xa) and bool(xb) and (xa == xb or xa in xb or xb in xa)
    return False


def run_extractor(text, disease):
    """只读调用仓库抽取器，返回 [(pred, tail, conf)]，仅保留 3 个关系。"""
    ents = med_asset._entities(text, disease)
    asset = {"asset_id": "EXT", "entities": ents,
             "provenance": {"quote": text[:200], "standard_ref": []}}
    triples = build_graph._triples_from_assets([asset])
    return [(t["pred"], t["tail"], float(t.get("conf", 0.8)))
            for t in triples if t["pred"] in OUR_RELS]


def gold_of(rec, disease):
    """条件于疾病上下文、可映射的 gold 三元组集合 {(pred, tail)}。"""
    g = set()
    for s in rec.get("spo_list", []):
        r = REL_MAP.get(s.get("predicate", ""))
        if r and s.get("subject") == disease:
            g.add((r, obj_value(s.get("object", ""))))
    return g


def best_tier(pred, tail, gold):
    """在 gold(同关系) 里找最佳匹配档位：exact/normalized/contained/none。"""
    same = [gt for (gp, gt) in gold if gp == pred]
    for tier in ("exact", "normalized", "contained"):
        for gt in same:
            if match(tail, gt, tier):
                return tier, gt
    return "none", None


TIER_RANK = {"none": 9, "contained": 3, "normalized": 2, "exact": 1}


def fp_subtype(pred, tail, gold, tier):
    if tier == "contained":
        return "surface_variant"          # 概念对得上，但表面形式不相等
    # 是否是「关系混淆」：tail 命中同条 gold 的其它关系
    other = {gt for (gp, gt) in gold if gp != pred}
    for gt in other:
        if match(tail, gt, "contained"):
            return "wrong_relation"
    if norm(tail, True) in GENERIC:
        return "generic_mention"
    return "spurious_object"


def main():
    ap = argparse.ArgumentParser(description="CMeIE 上评估弱监督抽取器 + 导出真实 TP/FP")
    ap.add_argument("--raw-dir", default="data/external/raw_cmeie")
    ap.add_argument("--split", default="dev", choices=["train", "dev"])
    ap.add_argument("--out", default="data/external/cmeie_real_tp_fp.jsonl")
    ap.add_argument("--primary", default="normalized",
                    choices=["exact", "normalized", "contained"],
                    help="真实 TP/FP 标注所用主口径（默认 normalized）")
    ap.add_argument("--max-records", type=int, default=0, help="0=全量")
    args = ap.parse_args()

    raw = Path(args.raw_dir)
    path = find_file(raw, args.split)
    recs = load_records(path)
    if args.max_records > 0:
        recs = recs[: args.max_records]

    # 三档口径的混淆计数
    conf = {m: {"tp": 0, "fp": 0, "fn": 0,
                "per": defaultdict(lambda: [0, 0, 0])} for m in TIER_RANK if m != "none"}
    n_pred_records = 0
    n_empty_ctx = 0
    gold_all = 0          # 全部可映射 gold（不限头）
    gold_cond = 0         # 条件于疾病上下文后的 gold
    fp_subtypes = Counter()
    out_rows = []

    for rid, rec in enumerate(recs):
        text = rec.get("text", "")
        dis = disease_ctx(rec)
        if not dis:
            n_empty_ctx += 1
        # gold 统计（全量 vs 条件）
        for s in rec.get("spo_list", []):
            if REL_MAP.get(s.get("predicate", "")):
                gold_all += 1
        gold = gold_of(rec, dis)
        gold_cond += len(gold)

        preds = run_extractor(text, dis) if dis else []
        if preds:
            n_pred_records += 1
        # 去重预测（同 pred,tail 只算一次）
        pred_set = {}
        for p, t, c in preds:
            pred_set.setdefault((p, t), c)

        # 三档口径 P/R/F1
        for m in ("exact", "normalized", "contained"):
            thr = TIER_RANK[m]
            tp = fp = 0
            matched_gold = set()
            for (p, t) in pred_set:
                tier, gt = best_tier(p, t, gold)
                ok = TIER_RANK[tier] <= thr
                if ok:
                    tp += 1
                    conf[m]["per"][p][0] += 1
                    matched_gold.add((p, gt))
                else:
                    fp += 1
                    conf[m]["per"][p][1] += 1
            fn = len(gold - matched_gold)
            conf[m]["tp"] += tp
            conf[m]["fp"] += fp
            conf[m]["fn"] += fn
            for (p, gt) in (gold - matched_gold):
                conf[m]["per"][p][2] += 1

        # 主口径的真实 TP/FP 导出（ALOR 候选格式）
        thr = TIER_RANK[args.primary]
        for (p, t), c in pred_set.items():
            tier, gt = best_tier(p, t, gold)
            is_tp = TIER_RANK[tier] <= thr
            sub = None if is_tp else fp_subtype(p, t, gold, tier)
            if sub:
                fp_subtypes[sub] += 1
            out_rows.append({
                "head": dis, "pred": p, "tail": t,
                "head_type": "Disease", "tail_type": REL_TAILTYPE.get(p, ""),
                "conf": c, "std_ref": [],
                "hit_gold": is_tp,
                "is_error": not is_tp,
                "error_type": (f"real_fp:{sub}" if not is_tp else None),
                "source": "CMeIE", "split": args.split, "record_id": rid,
                "text": text, "match_tier": tier, "matched_gold": gt,
                "fp_subtype": sub,
            })

    # ---------- 报告 ----------
    def prf(tp, fp, fn):
        p = tp / (tp + fp) if tp + fp else 0.0
        r = tp / (tp + fn) if tp + fn else 0.0
        f = 2 * p * r / (p + r) if p + r else 0.0
        return p, r, f

    print("=" * 70)
    print(f"CMeIE 弱监督抽取评测  split={args.split}  文件={path.name}")
    print("=" * 70)
    print(f"记录数: {len(recs)}  有预测的记录: {n_pred_records} "
          f"({100*n_pred_records/len(recs):.1f}%)  疾病上下文为空: {n_empty_ctx}")
    print(f"gold 三元组: 全量可映射={gold_all}  条件于疾病上下文={gold_cond} "
          f"(头不匹配丢弃 {gold_all-gold_cond})")

    for m in ("exact", "normalized", "contained"):
        c = conf[m]
        p, r, f = prf(c["tp"], c["fp"], c["fn"])
        mark = "  <== 主口径" if m == args.primary else ""
        print(f"\n--- 口径 {m} ---{mark}  TP={c['tp']} FP={c['fp']} FN={c['fn']} | "
              f"P={p:.3f} R={r:.3f} F1={f:.3f}")
        for rel in OUR_RELS:
            a, b, d = c["per"][rel]
            pp, rr, ff = prf(a, b, d)
            print(f"    {rel:6s}: TP={a:4d} FP={b:4d} FN={d:4d} | "
                  f"P={pp:.3f} R={rr:.3f} F1={ff:.3f}")

    # 真实 FP 子类型
    print("\n--- 主口径真实 FP 子类型分布 ---")
    for k, v in fp_subtypes.most_common():
        print(f"    {k}: {v}")
    n_tp = sum(1 for r in out_rows if not r["is_error"])
    n_fp = sum(1 for r in out_rows if r["is_error"])
    print(f"\n真实样本导出: TP={n_tp}  FP={n_fp}  合计={len(out_rows)} -> {args.out}")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as fh:
        for r in out_rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("（输出为 CMeIE 衍生数据，CC BY-NC-SA 4.0，勿入库）")


if __name__ == "__main__":
    main()
