"""外部标准码表查询模块：ALOR S 维"值校验"的数据底座。

背景：ALOR 的 tail_rarity 用"编码在图里有没有出现过"近似"编码是否可信"，
存在对合成错误过拟合的风险（全新正确实体同样 unseen tail）。本模块把判定
升级为"编码在**官方标准库**里是否真实存在"——图外但表内的正确码不再误伤，
格式合法但表内不存在的伪造码被 S 维直接抓到。

覆盖边界（如实声明，不编造码表）：
- ICD-10：仓库自带《ICD-10-国家临床版2.0.xlsx》（35,862 条），✅ 支持值校验
- ICD-9-CM-3：仓库自带《手术操作分类代码国家临床版3.0.xlsx》（国卫办医函〔2020〕438 号，
  主表+增加+修改共约 14.4k 码），✅ 支持值校验；「停用」表内不作为 valid 依据
- ATC：仓库内**无官方码表** → 返回 "uncovered"，值校验不惩罚，
  该体系维持原有 S 信号（体系错位/约束违反等），待接入官方表后启用。

匹配语义（国家临床版是 WHO 首发码的扩展）：
- 精确命中 → valid（如 M80.5 若表内直存）
- 前缀命中：输入码是表内某条目的前缀 → valid（WHO 核心码写法 C22.0 ⊂ 表内 C22.000）
- 反向包含：输入码以表内条目为前缀（截断/加扩展的合法变体）→ valid
- 否则 → invalid（"格式合法但值不存在"）
已知局限：前缀语义会把 Z90.10 这类"合法首位截断"误判为 valid（表内 Z90.1xx 存在）；
对伪造码空间的实测判出率约 83%（详见评测报告），宁可漏判不误伤正确边。

实现：纯 stdlib（zipfile + ElementTree）解析 xlsx，无 openpyxl 环境依赖
（云端/本地 venv 版本不一致也能跑）；懒加载 + 进程级缓存，35k 条目加载一次 <1s。
"""

from __future__ import annotations

import bisect
import os
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
# 与 server.py 的 ICD_XLSX 同源：环境变量优先，缺省回落到仓库内国标表
ICD10_XLSX = Path(os.getenv(
    "ICD_STANDARD_XLSX",
    str(ROOT / "data" / "standards" / "ICD-10-国家临床版2.0.xlsx"),
))
ICD9_XLSX = Path(os.getenv(
    "ICD9_STANDARD_XLSX",
    str(ROOT / "data" / "standards" / "ICD-9-CM-3-国家临床版3.0.xlsx"),
))

# 本模块当前有官方表的体系；其余体系 check 返回 "uncovered"
COVERED_SYSTEMS = {"ICD-10", "ICD-9-CM-3"}

# ICD-9-CM-3 国临版 3.0 是多 sheet 工作簿：主表 + 年度增补，"停用"不作为 valid 依据
ICD9_VALID_SHEETS = ("3.0", "增加", "修改")

_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def _parse_icd10(path: Path) -> tuple[frozenset[str], dict[str, str]]:
    """零依赖解析 xlsx 第 1 列（编码）/第 2 列（名称），跳过表头。"""
    with zipfile.ZipFile(path) as z:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(_NS + "si"):
                shared.append("".join(t.text or "" for t in si.iter(_NS + "t")))
        sheet = next(n for n in z.namelist()
                     if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
        codes: set[str] = set()
        names: dict[str, str] = {}
        root = ET.fromstring(z.read(sheet))
        for row in root.iter(_NS + "row"):
            cells = list(row)
            if not cells:
                continue

            def val(cell) -> str:
                v = cell.find(_NS + "v")
                if v is None or v.text is None:
                    return ""
                return shared[int(v.text)] if cell.get("t") == "s" else v.text

            code = val(cells[0]).strip().upper()
            if not code or code == "疾病诊断编码":
                continue
            codes.add(code)
            if len(cells) > 1:
                names[code] = val(cells[1]).strip()
    return frozenset(codes), names


def _sheet_paths(z: zipfile.ZipFile) -> dict[str, str]:
    """sheet 名 → xml 路径（多 sheet 工作簿不能假设 sheet1.xml 就是主表）。"""
    rels = {r.get("Id"): r.get("Target")
            for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
    out: dict[str, str] = {}
    for s in ET.fromstring(z.read("xl/workbook.xml")).iter(_NS + "sheet"):
        target = rels.get(s.get(_REL_NS + "id"), "")
        if not target:
            continue
        target = target.lstrip("/")
        out[s.get("name")] = target if target.startswith("xl/") else "xl/" + target
    return out


def _parse_icd9(path: Path) -> tuple[frozenset[str], dict[str, str]]:
    """解析《手术操作分类代码国家临床版3.0》：取 3.0/增加/修改 三个 sheet 的
    「主要编码」列（第 1 列）与手术操作名称（第 3 列），跳过表头与空码。"""
    codes: set[str] = set()
    names: dict[str, str] = {}
    with zipfile.ZipFile(path) as z:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(_NS + "si"):
                shared.append("".join(t.text or "" for t in si.iter(_NS + "t")))
        paths = _sheet_paths(z)

        def val(cell) -> str:
            v = cell.find(_NS + "v")
            if v is None or v.text is None:
                return ""
            return shared[int(v.text)] if cell.get("t") == "s" else v.text

        for name in ICD9_VALID_SHEETS:
            target = paths.get(name)
            if not target or target not in z.namelist():
                continue
            for row in ET.fromstring(z.read(target)).iter(_NS + "row"):
                cells = list(row)
                if not cells:
                    continue
                code = val(cells[0]).strip().upper()
                if not code or code == "主要编码":
                    continue
                codes.add(code)
                if len(cells) > 2 and code not in names:
                    names[code] = val(cells[2]).strip()
    return frozenset(codes), names


class StdCodeBook:
    """带缓存的标准码存在性查询。check 三态：valid / invalid / uncovered。

    多体系设计：内部按体系持有各自的码集合，ICD-10 额外把自身的
    `_codes/_sorted/_names/available` 作为兼容属性暴露（评测脚本 `bk._sorted`
    取"表内真实新码"探针池、`code_name` 查诊断名，均按 ICD-10 语义）。
    """

    def __init__(self, icd10_path: Path | None = None,
                 icd9_path: Path | None = None) -> None:
        self._path = icd10_path or ICD10_XLSX
        self._icd9_path = icd9_path or ICD9_XLSX
        self._loaded = False
        self._codes: frozenset[str] = frozenset()
        self._sorted: list[str] = []
        self._names: dict[str, str] = {}
        self.available = False
        # system -> (codes, sorted_codes, names)
        self._tables: dict[str, tuple[frozenset[str], list[str], dict[str, str]]] = {}
        self.icd9_available = False

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if self._path.exists():
            try:
                self._codes, self._names = _parse_icd10(self._path)
                self._sorted = sorted(self._codes)
                self.available = True
                self._tables["ICD-10"] = (self._codes, self._sorted, self._names)
            except Exception:
                # 表损坏/格式异常 → 全部降级为 uncovered，绝不误判 invalid
                self.available = False
        if self._icd9_path.exists():
            try:
                c9, n9 = _parse_icd9(self._icd9_path)
                if c9:
                    self._tables["ICD-9-CM-3"] = (c9, sorted(c9), n9)
                    self.icd9_available = True
            except Exception:
                self.icd9_available = False

    def has_system(self, system: str) -> bool:
        self._ensure_loaded()
        return system.upper() in self._tables

    @staticmethod
    def _match(c: str, sorted_codes: list[str]) -> bool:
        """编码在表内即算存在：精确 / 输入码是表内条目前缀 / 表内条目是输入码前缀。"""
        if not c:
            return False
        i = bisect.bisect_left(sorted_codes, c)
        if i < len(sorted_codes) and c == sorted_codes[i]:
            return True
        # 输入码是表内条目的前缀（WHO 核心码 → 国家扩展码；4 位手术码 → 6 位主码）
        if i < len(sorted_codes) and sorted_codes[i].startswith(c):
            return True
        # 表内条目是输入码的前缀（扩展/截断变体），回看同类目即可
        for k in range(min(i, len(sorted_codes)) - 1, max(i - 64, -1), -1):
            e = sorted_codes[k]
            if c.startswith(e):
                return True
            if not e.startswith(c[:3]):
                break
        return False

    def check_code(self, system: str, code: str) -> str:
        """system 大写（ICD-10/ICD-9-CM-3/ATC/...），code 原始编码串。"""
        system = system.upper()
        if system not in COVERED_SYSTEMS:
            return "uncovered"
        self._ensure_loaded()
        table = self._tables.get(system)
        if table is None:
            return "uncovered"  # 表缺失/损坏 → 降级不误判
        c = code.strip().upper()
        if not c:
            return "uncovered"
        return "valid" if self._match(c, table[1]) else "invalid"

    def check_ref(self, ref: str) -> str:
        """解析 "SYSTEM:CODE" 引用串；不含冒号 → not_a_code（不参与值校验）。

        临床路径原文常用斜杠并列多个手术码（如 `ICD-9-CM-3:50.22/50.3`、
        `68.3/68.4/68.5`），med_asset 的正则也按此抓取，故这里逐段判定：
        全部段存在 → valid；任一段不存在 → invalid（不放过伪造码）；
        体系无表 → uncovered。
        """
        if not ref or ":" not in ref:
            return "not_a_code"
        system, _, code = ref.partition(":")
        system = system.upper()
        if system not in COVERED_SYSTEMS:
            return "uncovered"
        self._ensure_loaded()
        if self._tables.get(system) is None:
            return "uncovered"
        parts = [p.strip().upper() for p in code.split("/") if p.strip()]
        if not parts:
            return "uncovered"
        verdicts = {self.check_code(system, p) for p in parts}
        if "invalid" in verdicts:
            return "invalid"
        if "valid" in verdicts:
            return "valid"
        return "uncovered"

    def code_name(self, code: str, system: str = "ICD-10") -> str | None:
        self._ensure_loaded()
        table = self._tables.get(system.upper())
        return table[2].get(code.strip().upper()) if table else None

    def sample_codes(self, n: int = 20, exclude: set[str] | None = None,
                     offset: int = 0, system: str = "ICD-10") -> list[str]:
        """确定性抽样：按排序位置取 n 个表内编码（供评测构造"表内新码"反例）。"""
        self._ensure_loaded()
        table = self._tables.get(system.upper())
        if table is None:
            return []
        exclude = {e.upper() for e in (exclude or set())}
        pool = [c for c in table[1] if c not in exclude]
        return pool[offset: offset + n]

    def coverage_summary(self) -> dict[str, Any]:
        self._ensure_loaded()
        return {
            "path": str(self._path),
            "icd9_path": str(self._icd9_path),
            "available": self.available,
            "covered_systems": sorted(self._tables),
            "uncovered_systems": [s for s in ("ICD-9-CM-3", "ATC")
                                  if s not in self._tables],
            "icd10_entries": len(self._codes),
            "icd9_entries": len(self._tables.get("ICD-9-CM-3", ((),))[0]),
        }


_BOOK: StdCodeBook | None = None


def get_codebook(reload: bool = False) -> StdCodeBook:
    """进程级单例。首次调用加载 xlsx（约 0.5s，35k 条），此后全部复用缓存；
    调用方依赖 `available` 标志判断能否值校验，故在返回前确保已尝试加载。
    """
    global _BOOK
    if _BOOK is None or reload:
        _BOOK = StdCodeBook()
        _BOOK._ensure_loaded()
    return _BOOK


if __name__ == "__main__":
    import json
    bk = get_codebook()
    print(json.dumps(bk.coverage_summary(), ensure_ascii=False, indent=2))
    for probe in ["ICD-10:C22.0", "ICD-10:M80.5", "ICD-10:Z9x.xx",
                  "ICD-10:H05.302", "ATC:L01XA03",
                  "ICD-9-CM-3:79.36", "ICD-9-CM-3:50.22",
                  "ICD-9-CM-3:49.7905", "ICD-9-CM-3:7906", "ICD-9-CM-3:49.7912"]:
        print(f"  {probe:24s} -> {bk.check_ref(probe)}")
