"""生成初赛提交包 `提交包.zip`（对应 `docs/scoring_analysis.md` P0-4 / F3）。

官方要求：**完整代码作为单独附件（必选），与文档一并打包上传**。手工整理最容易出的事故
恰恰是把不该带的东西带上：仓库里确实存在 `Operations.md`（本机 venv 路径 +
「真实 API Key，见内部文档」占位行）、报告 JSON 里的 `/home/iizom/…` 绝对路径、
以及 `docs/scoring_analysis.md` 这种内部自评备忘。所以打包必须脚本化，且**剔除
规则、脱敏规则、完整性校验全部可复跑、可审计**，而不是靠人肉记忆。

做三件事：
  1. 文件集 = `git ls-files`（.gitignore 已经把 CMeIE 派生样本、中文 PDF 原件、
     `agent.md`、`.env*`、`*.db.bak`、`__pycache__` 挡在外面——**许可决定已经编码在
     .gitignore 里，打包直接继承它**，不另起一套排除逻辑）；再叠加两个内部文件排除
     与一层 deny-glob 防御（万一有人 force-add）。
  2. 文本文件脱敏后再入包（工作区不动，本地复跑仍用真实路径）：
     仓库根前缀 → 相对路径；其余本机绝对路径 → `<本地数据目录>`；疑似密钥 → `<已脱敏>`。
     JSON 脱敏后必须仍能 `json.loads`，防止正则吃引号把报告改坏。
  3. `MANIFEST.sha256` 写进包内并打印（逐文件 sha256 + 字节数 + 文件 sha256），
     zip 用固定时间戳——内容不变则包不变，队友之间比对 sha256 即可确认同步。

用法：
  python3 docs/build_submission.py                 # 打包（会先重跑 build_docx 保证最新）
  python3 docs/build_submission.py --no-docx       # 只打包，不重新生成 Word
  python3 docs/build_submission.py --include-internal  # 连内部备忘一起打（默认排除）
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath

REPO = Path(__file__).resolve().parent.parent
OUT_ZIP = REPO / "提交包.zip"

# ---------- 文件集 ----------
# .gitignore 已按许可排除原始数据；这里只补两类**不该发给评委**的内部文件：
#   Operations.md          本机运维（venv 路径、Key 占位行），且 scoring_analysis 明确点名
#   scoring_analysis.md    自评短板备忘，属内部策略文档，非交付物内容
INTERNAL_ONLY = {"Operations.md", "docs/scoring_analysis.md"}
# 最后防线：即使被 force-add 进 git 也不入包
DENY_RE = re.compile(
    r"(^|/)(__pycache__|\.venv|node_modules)(/|$)"
    r"|\.db\.bak$|^\.env|\.env\.$|(^|/)\.DS_Store$|(^|/)agent\.md$"
    r"|\.local\.md$|(^|/)\.workbuddy/"
)

# ---------- 脱敏 ----------
# 顺序敏感：仓库根必须比家目录先替换。Mac 端仓库根见 memory（project_ict_two_machines）。
PREFIX_RULES = [
    ("/home/iizom/ICT/", ""),                                   # 本机仓库根 → 相对路径
    ("/Users/liuzejiang/Downloads/claude-code-haha-main/ICT/", ""),
    ("/home/iizom/", "~/"),
    ("/Users/liuzejiang/", "~/"),
    ("/mnt/linuxE/ICT-data", "<本地数据目录>"),                  # 外部数据下载盘
    ("/mnt/data/ML", "<本地工作目录>"),                          # Operations 类 venv/比赛目录
]
# 兜底探测：替换后仍残留的绝对路径（应恒为 0，非 0 就打印出来人工看）
RESIDUAL_RE = re.compile(r"/(?:mnt|home|Users|data/Downloads)/[^\s\"'`,）)]*")
SECRET_RES = [
    (re.compile(r"(?i)\b(api[_-]?key|secret|password|passwd|token)\b\s*[:=]\s*['\"][^'\"]{6,}['\"]"),
     r"\1=<已脱敏>"),
    (re.compile(r"\bsk-[A-Za-z0-9]{12,}\b"), "<已脱敏>"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{16,}\b"), "Bearer <已脱敏>"),
]
TEXT_EXT = {".md", ".py", ".json", ".jsonl", ".txt", ".sh", ".yaml", ".yml",
            ".toml", ".cfg", ".ini", ".csv", ".tsv", ".sql", ".html"}


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def git_tracked_files() -> list[str]:
    """-z 取原始字节再解码：仓库里有带空格和中文的文件名，默认输出会被八进制转义。"""
    out = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z"],
                         capture_output=True, check=True).stdout
    return [p.decode("utf-8") for p in out.split(b"\0") if p]


def sanitize_text(raw: str) -> tuple[str, int, int]:
    """返回 (脱敏后文本, 路径替换次数, 密钥替换次数)。"""
    n_path = n_secret = 0
    for prefix, repl in PREFIX_RULES:
        if prefix in raw:
            n_path += raw.count(prefix)
            raw = raw.replace(prefix, repl)
    raw, n = RESIDUAL_RE.subn("<本地路径>", raw)
    n_path += n
    for pat, repl in SECRET_RES:
        raw, n = pat.subn(repl, raw)
        n_secret += n
    return raw, n_path, n_secret


def collect_members(include_internal: bool) -> list[tuple[str, Path]]:
    members = []
    for rel in git_tracked_files():
        p = REPO / rel
        if not p.is_file():
            print(f"⚠️ git 索引里有但磁盘没有，跳过：{rel}")
            continue
        if (not include_internal) and rel in INTERNAL_ONLY:
            continue
        if DENY_RE.search(rel):
            print(f"⚠️ 命中 deny-glob，剔除：{rel}")
            continue
        members.append((rel, p))
    return members


def build_zip(members: list[tuple[str, Path]]) -> dict[str, int]:
    stats = {"files": 0, "bytes": 0, "path_hits": 0, "secret_hits": 0, "json_checked": 0}
    manifest: list[tuple[str, int, str]] = []  # (sha256, size, path)
    with zipfile.ZipFile(OUT_ZIP, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel, path in members:
            data = path.read_bytes()
            if path.suffix.lower() in TEXT_EXT:
                text = data.decode("utf-8", errors="replace")
                clean, n_path, n_secret = sanitize_text(text)
                data = clean.encode("utf-8")
                stats["path_hits"] += n_path
                stats["secret_hits"] += n_secret
                if path.suffix.lower() == ".json":
                    try:
                        json.loads(clean)
                        stats["json_checked"] += 1
                    except json.JSONDecodeError as e:
                        sys.exit(f"❌ 脱敏把 JSON 改坏了：{rel}: {e}")
                elif path.suffix.lower() == ".jsonl":
                    for i, ln in enumerate(clean.splitlines()):
                        if ln.strip():
                            try:
                                json.loads(ln)
                                stats["json_checked"] += 1
                            except json.JSONDecodeError as e:
                                sys.exit(f"❌ 脱敏把 JSONL 改坏了：{rel}:{i+1}: {e}")
                # 入包前最后一道闸：文本里不许再有本机绝对路径
                if leak := RESIDUAL_RE.search(clean):
                    sys.exit(f"❌ {rel} 脱敏后仍残留绝对路径：{leak.group()}")
            arc = PurePosixPath("code", rel).as_posix()
            info = zipfile.ZipInfo(arc, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, data)
            # 清单记 zip 内的实际路径（code/…），解压到根目录即可 `sha256sum -c MANIFEST.sha256`
            manifest.append((sha256_bytes(data), len(data), arc))
            stats["files"] += 1
            stats["bytes"] += len(data)

        man_lines = [f"{h}  {p}" for h, s, p in manifest]
        sizes = "\n".join(f"# {s:>9}  {p}" for h, s, p in manifest)
        zf.writestr(zipfile.ZipInfo("MANIFEST.sha256", date_time=(2026, 1, 1, 0, 0, 0)),
                    ("\n".join(man_lines) + "\n").encode("utf-8"))
        zf.writestr(zipfile.ZipInfo("MANIFEST.detail.txt", date_time=(2026, 1, 1, 0, 0, 0)),
                    (f"# sha256 逐文件清单（标准格式见 MANIFEST.sha256）\n"
                     f"# 共 {len(manifest)} 个文件，{stats['bytes']} 字节\n"
                     f"# 路径脱敏 {stats['path_hits']} 处，密钥脱敏 {stats['secret_hits']} 处\n\n"
                     + sizes).encode("utf-8"))
    return stats


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-docx", action="store_true", help="不重新生成 Word（默认先跑 build_docx）")
    ap.add_argument("--include-internal", action="store_true",
                    help=f"连内部文件一起打（默认排除 {sorted(INTERNAL_ONLY)}）")
    args = ap.parse_args()

    if not args.no_docx:
        subprocess.run([sys.executable, str(REPO / "docs/build_docx.py")],
                       check=True, capture_output=True)
        print("已重新生成 Word（build_docx.py）")

    members = collect_members(args.include_internal)
    docx = [r for r, _ in members if r.endswith(".docx")]
    if not docx:
        sys.exit("❌ 包里没有 Word 交付物（检查 build_docx 输出是否被 git 跟踪）")
    stats = build_zip(members)

    zb = OUT_ZIP.read_bytes()
    print(f"\n提交包已生成：{OUT_ZIP.name}")
    print(f"  文件 {stats['files']} 个 / 内容 {stats['bytes']:,} 字节 / 包体 {len(zb):,} 字节")
    print(f"  脱敏：绝对路径 {stats['path_hits']} 处，密钥样式 {stats['secret_hits']} 处，"
          f"JSON 完整性校验 {stats['json_checked']} 个全过")
    print(f"  Word：{docx}")
    excluded = sorted(INTERNAL_ONLY) if not args.include_internal else []
    print(f"  内部文件排除：{excluded or '无（--include-internal）'}")
    print(f"  包体 sha256：{sha256_bytes(zb)}")
    print("  复核：解压后 `sha256sum -c MANIFEST.sha256`（路径前缀为 code/）")


if __name__ == "__main__":
    main()
