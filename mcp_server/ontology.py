"""种子本体与知识图谱存储：低资源场景下的半自动本体构建底座。

- 种子本体：从 ICD-10 / ICD-9-CM-3 / ATC 标准生成骨架（零标注）
- 图库：SQLite 存三元组，每条绑定 asset_id + 原文引用 + 标准编码 + 本体版本
- 版本化：支持 diff，让"可进化"看得见
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data/kg/knowledge_graph.db"


def _ver_tuple(v: str) -> tuple[int, ...]:
    """`v0.10` → (0, 10)。版本号比较/排序一律走数值序，字符串序会把 v0.10 排到 v0.2 前。"""
    core = v.strip().lstrip("vV")
    parts = core.split(".")
    try:
        return tuple(int(p) for p in parts)
    except ValueError:  # 非规范版本串（如 "draft"）退化为最小桶，不抛
        return (-1, 0)


def next_version(db_path: Path = DEFAULT_DB) -> str:
    """当前最新版本 +0.1（v0.4 → v0.5）；空库回落到种子版本 v0.1。"""
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        vs = [r[0] for r in conn.execute(
            "SELECT DISTINCT ontology_version FROM triples")]
    if not vs:
        return SEED_ONTOLOGY["version"]
    latest = max(vs, key=_ver_tuple)
    t = _ver_tuple(latest)
    if len(t) >= 2:
        return f"v{t[0]}.{t[1] + 1}"
    return f"v{t[0]}.1"

# 种子本体骨架：类、关系模式、约束（domain/range）
SEED_ONTOLOGY: dict[str, Any] = {
    "version": "v0.1",
    "classes": ["Disease", "Operation", "Drug", "Exam", "Code", "Guideline", "Population"],
    "relations": {
        "对应标准编码": {"domain": "Disease", "range": "Code"},
        "需检查": {"domain": "Disease", "range": "Exam"},
        "推荐治疗": {"domain": "Disease", "range": "Drug/Operation"},
        "依据指南": {"domain": "Operation/Drug", "range": "Guideline"},
        "禁忌人群": {"domain": "Drug", "range": "Population"},
        "药物类别": {"domain": "Drug", "range": "Code"},
    },
    "standard_systems": {
        "Disease": "ICD-10",
        "Operation": "ICD-9-CM-3",
        "Drug": "ATC",
    },
}


def init_db(db_path: Path = DEFAULT_DB) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS triples (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                head TEXT NOT NULL,
                pred TEXT NOT NULL,
                tail TEXT NOT NULL,
                head_type TEXT,
                tail_type TEXT,
                asset_id TEXT,
                quote TEXT,
                std_ref TEXT,
                ontology_version TEXT,
                conf REAL,
                reviewer TEXT,
                status TEXT DEFAULT 'unverified',
                created_at TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_head ON triples(head)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tail ON triples(tail)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_asset ON triples(asset_id)")
        conn.commit()


# 模型侧常见字段名 → 内部规范名。契约靠 schema 传不下去（triples_json 是裸字符串），
# 只能在这里做宽松归一 + 缺字段显式报错，不再让 KeyError 裸抛。
FIELD_ALIAS = {"subject": "head", "predicate": "pred", "relation": "pred",
               "object": "tail", "evidence": "quote", "confidence": "conf",
               "standard_ref": "std_ref"}


def upsert_triples(triples: list[dict[str, Any]], ontology_version: str,
                   reviewer: str = "auto", db_path: Path = DEFAULT_DB) -> dict[str, Any]:
    """版本化入库：同 (head,pred,tail,version) 去重；返回写入结果与 diff。"""
    init_db(db_path)
    added, skipped = 0, 0
    with sqlite3.connect(db_path) as conn:
        for i, raw in enumerate(triples):
            t = {FIELD_ALIAS.get(k, k): v for k, v in raw.items()}
            missing = {"head", "pred", "tail"} - t.keys()
            if missing:
                raise ValueError(
                    f"第 {i} 条三元组缺少字段 {sorted(missing)}；"
                    f"需要的键是 head/pred/tail（subject→head、relation→pred、object→tail 会自动兼容）")
            head, pred, tail = t["head"], t["pred"], t["tail"]
            cur = conn.execute(
                "SELECT id FROM triples WHERE head=? AND pred=? AND tail=? AND ontology_version=?",
                (head, pred, tail, ontology_version),
            )
            if cur.fetchone():
                skipped += 1
                continue
            # 无证据边的诚实默认：拿不到 asset_id 就不能自称"自动可信"，落 unverified
            status = t.get("status") or ("auto" if t.get("asset_id") else "unverified")
            conn.execute("""
                INSERT INTO triples
                (head, pred, tail, head_type, tail_type, asset_id, quote, std_ref,
                 ontology_version, conf, reviewer, status, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (
                head, pred, tail,
                t.get("head_type"), t.get("tail_type"),
                t.get("asset_id"), t.get("quote"),
                json.dumps(t.get("std_ref", []), ensure_ascii=False),
                ontology_version, t.get("conf", 0.8), reviewer,
                status,
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
            ))
            added += 1
        conn.commit()
        total = conn.execute("SELECT COUNT(*) FROM triples").fetchone()[0]
    return {
        "added": added, "skipped": skipped, "total": total,
        "ontology_version": ontology_version, "reviewer": reviewer,
    }


def multi_hop_query(start: str, max_hops: int = 3, relation_filter: str | None = None,
                    db_path: Path = DEFAULT_DB) -> dict[str, Any]:
    """图多跳查询：BFS 展开，每跳绑定 provenance，输出可溯源路径。"""
    init_db(db_path)
    visited: set[str] = {start}
    frontier: list[tuple[str, int, list[dict[str, Any]]]] = [(start, 0, [])]
    paths: list[dict[str, Any]] = []
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        while frontier:
            node, hop, trail = frontier.pop(0)
            if hop >= max_hops:
                continue
            # DISTINCT：同一三元组在 v0.1~v0.4 各存一行而输出 step 不含版本号；
            # 不去重时重复 1-hop 高 conf 边会挤占 Top-10，跨文档链被截断（v0.4 后回归）。
            sql = ("SELECT DISTINCT head,pred,tail,asset_id,quote,std_ref,conf,status"
                   " FROM triples WHERE head=?")
            params: list[Any] = [node]
            if relation_filter:
                sql += " AND pred=?"
                params.append(relation_filter)
            rows = conn.execute(sql, params).fetchall()
            for r in rows:
                step = {
                    "head": r["head"], "pred": r["pred"], "tail": r["tail"],
                    "asset_id": r["asset_id"], "quote": r["quote"],
                    "std_ref": json.loads(r["std_ref"] or "[]"),
                    "conf": r["conf"], "status": r["status"], "hop": hop + 1,
                }
                new_trail = trail + [step]
                paths.append({"steps": new_trail, "conf": round(
                    sum(s["conf"] for s in new_trail) / len(new_trail), 2)})
                if r["tail"] not in visited:
                    visited.add(r["tail"])
                    frontier.append((r["tail"], hop + 1, new_trail))
    paths.sort(key=lambda p: p["conf"], reverse=True)
    return {"start": start, "max_hops": max_hops, "paths_found": len(paths),
            "paths": paths[:10]}


def version_diff(old: str, new: str, db_path: Path = DEFAULT_DB) -> dict[str, Any]:
    """两版本三元组 diff（累积语义），用于演示本体的动态进化。

    入库既有"build_graph 每版全量快照"也有"kg_upsert 工具增量写"两种来源，
    按各自版本行直接做差会把增量写的"未复制旧边"误报成"全部删除"（实测
    v0.4→v0.5 只加 3 条却报 removed=296）。因此统一按版本链累积比较：
    一个版本的集合 = 版本号 ≤ 它的全部行之并集。版本不存在时显式报错，
    不再把"空集合"当合法输入。
    """
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        vs = [r[0] for r in conn.execute(
            "SELECT DISTINCT ontology_version FROM triples")]
        missing = [v for v in (old, new) if v not in vs]
        if missing:
            raise ValueError(
                f"版本 {missing} 不存在；现有版本：{sorted(vs, key=_ver_tuple)}")

        def cumulative(v: str) -> set[tuple[str, str, str]]:
            keep = [x for x in vs if _ver_tuple(x) <= _ver_tuple(v)]
            ph = ",".join("?" * len(keep))
            return {tuple(r) for r in conn.execute(
                f"SELECT head,pred,tail FROM triples WHERE ontology_version IN ({ph})",
                keep)}
        old_set, new_set = cumulative(old), cumulative(new)
    return {
        "from": old, "to": new, "semantics": "cumulative",
        "added": [list(x) for x in sorted(new_set - old_set)],
        "removed": [list(x) for x in sorted(old_set - new_set)],
        "unchanged_count": len(old_set & new_set),
    }


def get_stats(db_path: Path = DEFAULT_DB) -> dict[str, Any]:
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        total = conn.execute("SELECT COUNT(*) FROM triples").fetchone()[0]
        versions = [r[0] for r in conn.execute(
            "SELECT DISTINCT ontology_version FROM triples")]
        by_pred = {r[0]: r[1] for r in conn.execute(
            "SELECT pred, COUNT(*) FROM triples GROUP BY pred")}
    # 数值排序 + 显式 latest_version：别让调用方从字符串序里自己猜哪个是最新
    versions.sort(key=_ver_tuple)
    return {"total_triples": total, "versions": versions,
            "latest_version": versions[-1] if versions else None,
            "by_predicate": by_pred}


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "--seed":
        Path("data/kg/seed_ontology.json").parent.mkdir(parents=True, exist_ok=True)
        Path("data/kg/seed_ontology.json").write_text(
            json.dumps(SEED_ONTOLOGY, ensure_ascii=False, indent=2), encoding="utf-8")
        print("种子本体已写入 data/kg/seed_ontology.json")
    else:
        print(json.dumps(get_stats(), ensure_ascii=False, indent=2))
