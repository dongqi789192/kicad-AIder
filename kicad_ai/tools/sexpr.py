"""轻量 KiCad S 表达式解析 / 序列化工具（零外部依赖）。

用于读写 ``.kicad_sch``、``.kicad_sym``、``fp-lib-table``、``sym-lib-table`` 等文件。
解析结果为嵌套 list；带引号的字符串用 ``QStr`` 表示以保留类型信息。
每个解析出的列表节点带有 ``start`` / ``end`` 字符偏移，便于对原文本做局部替换。
"""

from __future__ import annotations

from typing import Iterator


class QStr(str):
    """带引号的字符串字面量。"""


class Node(list):
    """带源文本偏移的 S 表达式列表。"""

    start: int = 0
    end: int = 0


class SExprError(ValueError):
    """S 表达式解析错误。"""


def _tokenize(text: str) -> Iterator[tuple[str, object, int, int]]:
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch == ";":  # 行注释
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "(":
            yield ("(", "(", i, i + 1)
            i += 1
            continue
        if ch == ")":
            yield (")", ")", i, i + 1)
            i += 1
            continue
        if ch == '"':
            start = i
            i += 1
            chars = []
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    if nxt == "n":
                        chars.append("\n")
                    elif nxt == "t":
                        chars.append("\t")
                    else:
                        chars.append(nxt)
                    i += 2
                    continue
                if c == '"':
                    i += 1
                    break
                chars.append(c)
                i += 1
            else:
                raise SExprError(f"未闭合的字符串（起始位置 {start}）")
            yield ("str", QStr("".join(chars)), start, i)
            continue
        start = i
        while i < n and not text[i].isspace() and text[i] not in "()\"":
            i += 1
        yield ("atom", text[start:i], start, i)


def parse(text: str) -> list:
    """解析文本，返回顶层节点列表。"""
    tokens = list(_tokenize(text))
    pos = 0
    stack: list[Node] = []
    roots: list = []

    def add(node):
        if stack:
            stack[-1].append(node)
        else:
            roots.append(node)

    while pos < len(tokens):
        kind, value, start, end = tokens[pos]
        if kind == "(":
            node = Node()
            node.start = start
            node.end = end
            add(node)
            stack.append(node)
        elif kind == ")":
            if not stack:
                raise SExprError(f"多余的 ')'（位置 {start}）")
            node = stack.pop()
            node.end = end
        elif kind == "str":
            add(QStr(value))
        else:
            add(value)
        pos += 1
    if stack:
        raise SExprError("括号未闭合")
    return roots


def parse_one(text: str) -> Node:
    roots = parse(text)
    if not roots:
        raise SExprError("空 S 表达式")
    root = roots[0]
    if not isinstance(root, Node):
        raise SExprError("顶层不是列表")
    return root


def _escape(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )


def dump(node) -> str:
    """把解析结果序列化回 S 表达式文本。"""
    if isinstance(node, QStr):
        return f'"{_escape(str(node))}"'
    if isinstance(node, list):
        return "(" + " ".join(dump(item) for item in node) + ")"
    return str(node)


def head(node) -> str:
    """节点头关键字（如 'symbol'、'wire'）。"""
    if isinstance(node, list) and node and not isinstance(node[0], list):
        return str(node[0])
    return ""


def children(node, name: str) -> list:
    """直接子节点中头部等于 name 的列表。"""
    return [c for c in node if isinstance(c, list) and head(c) == name]


def first_child(node, name: str):
    for c in node:
        if isinstance(c, list) and head(c) == name:
            return c
    return None


def child_value(node, name: str, default=None):
    """获取 ``(name value)`` 形式的子节点值。"""
    c = first_child(node, name)
    if c is None or len(c) < 2:
        return default
    return c[1]


def find_all(node, name: str) -> list:
    """递归查找所有头部为 name 的节点。"""
    found = []
    if isinstance(node, list):
        if head(node) == name:
            found.append(node)
        for item in node:
            if isinstance(item, list):
                found.extend(find_all(item, name))
    return found


def unquote(value) -> str:
    return str(value) if value is not None else ""


def insert_before_close(text: str, snippet: str) -> str:
    """在顶层右括号前插入一段 S 表达式（保留原文本其余部分）。"""
    idx = text.rstrip().rfind(")")
    if idx < 0:
        raise SExprError("找不到顶层右括号")
    return text[:idx].rstrip() + "\n  " + snippet.strip() + "\n" + text[idx:]


def remove_top_level(text: str, predicate) -> tuple[str, bool]:
    """删除第一个满足 predicate(node) 的节点（按文档顺序深度优先）。返回 (新文本, 是否删除)。"""
    roots = parse(text)

    def _find(node):
        if not isinstance(node, Node):
            return None
        if predicate(node):
            return node
        for child in node:
            if isinstance(child, Node):
                found = _find(child)
                if found is not None:
                    return found
        return None

    for root in roots:
        target = _find(root)
        if target is not None:
            return text[: target.start] + text[target.end :], True
    return text, False


def top_level_nodes(text: str) -> list[Node]:
    return [n for n in parse(text) if isinstance(n, Node)]
