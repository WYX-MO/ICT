"""无依赖的文本匹配工具（`server.py` 的 `hybrid_search` 用，独立成模块是为了能离线单测）。

为什么单列一个文件：`server.py` 顶部 `from mcp.server.fastmcp import FastMCP`，本地
（以及任何未装 MCP 依赖的环境）**导入即失败**，主链路里的匹配规则就没法跑单元测试。
把规则抽到这里后，`evaluation/test_main_chain_fixes.py` 可以直接测生产代码本身，
而不是测一份抄写的副本——副本测试是最容易自欺的测试。

背景缺陷（2026-12-09，`verify_image_pipeline_zh.py` 记录为 known_fail）：
`hybrid_search` 原先是裸 substring 匹配，OCR 把"经皮冠状动脉介入治疗"折行切成
"经皮冠状动脉\n介入治疗"后，整词查询命中不了同一条资产，图文检索链路因此断在最后一米。
"""

from __future__ import annotations

import re

_WS_RE = re.compile(r"\s+")


def compact(s: str) -> str:
    """抹掉所有空白（含换行/全角空格/制表符）。"""
    return _WS_RE.sub("", s)


def is_cjk_ish(token: str) -> bool:
    """汉字占比 ≥ 1/2 才算"中文 token"（`CT平扫` 这类混排也覆盖）。

    门槛存在的原因：对英文整段抹空白会让 `edit` 命中 "record it" 这类跨词 false
    positive，而中文没有词间空格、折行才是主要失效来源。宁可只修一半，也不要
    用一个修复引入一类新的误报。
    """
    han = sum(1 for ch in token if "一" <= ch <= "鿿")
    return han * 2 >= len(token)


def token_matches(token: str, text: str, text_compact: str | None = None) -> bool:
    """单 token 是否命中该段文本：先原样匹配，中文 token 再走去空白回退。

    `text_compact` 允许调用方对同一篇资产只算一次，避免逐 token 重复扫全文。
    """
    if not token:
        return False
    if token in text:
        return True
    if not is_cjk_ish(token):
        return False
    return compact(token) in (text_compact if text_compact is not None else compact(text))
