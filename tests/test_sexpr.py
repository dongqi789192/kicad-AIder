import pytest

from kicad_ai.tools import sexpr
from kicad_ai.tools.sexpr import QStr, SExprError


def test_parse_and_dump_roundtrip():
    text = '(kicad_sch (version 20230121) (title_block (title "Hello \\"KiCad\\"") (rev "A")))'
    roots = sexpr.parse(text)
    assert len(roots) == 1
    root = roots[0]
    assert sexpr.head(root) == "kicad_sch"
    assert sexpr.child_value(root, "version") == "20230121"
    title = sexpr.first_child(sexpr.first_child(root, "title_block"), "title")
    assert isinstance(title[1], QStr)
    assert str(title[1]) == 'Hello "KiCad"'
    dumped = sexpr.dump(root)
    again = sexpr.parse_one(dumped)
    assert sexpr.child_value(again, "version") == "20230121"
    assert str(sexpr.child_value(sexpr.first_child(again, "title_block"), "title")) == 'Hello "KiCad"'


def test_node_spans_and_remove_top_level():
    text = '(root\n  (item "a")\n  (item "b")\n  (other 1)\n)\n'
    roots = sexpr.parse(text)
    root = roots[0]
    assert text[root.start] == "(" and text[root.end - 1] == ")"
    items = sexpr.children(root, "item")
    assert len(items) == 2
    assert text[items[0].start : items[0].end] == '(item "a")'
    new_text, removed = sexpr.remove_top_level(text, lambda n: sexpr.head(n) == "item" and str(n[1]) == "b")
    assert removed
    assert "(item \"a\")" in new_text
    assert "(item \"b\")" not in new_text
    assert sexpr.head(sexpr.parse_one(new_text)) == "root"


def test_insert_before_close():
    text = '(root (a 1))\n'
    out = sexpr.insert_before_close(text, '(b 2)')
    root = sexpr.parse_one(out)
    assert sexpr.child_value(root, "a") == "1"
    assert sexpr.child_value(root, "b") == "2"


def test_parse_errors():
    with pytest.raises(SExprError):
        sexpr.parse('(root "unterminated)')
    with pytest.raises(SExprError):
        sexpr.parse("(root (nested)")
    with pytest.raises(SExprError):
        sexpr.parse("root)")
    with pytest.raises(SExprError):
        sexpr.parse_one("   ")


def test_find_all_and_comments():
    text = "(root ; comment\n (a (target 1)) (b (x (target 2))))"
    root = sexpr.parse_one(text)
    targets = sexpr.find_all(root, "target")
    assert [str(t[1]) for t in targets] == ["1", "2"]
    assert sexpr.child_value(root, "missing", "def") == "def"
