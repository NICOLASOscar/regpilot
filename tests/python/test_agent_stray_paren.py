from regpilot.agent import _drop_stray_parens

ERR = "/w/drv.c:3:{col}: error: expected ‘;’ before ‘)’ token\n"


def test_drops_the_paren_that_closes_nothing():
    code = ("int f(int a, int b, int c) {\n    int v;\n"
            "    v = (((a >> 4) - b) * (int)c)) >> 14;\n    return v;\n}\n")
    new, fixed = _drop_stray_parens(ERR.format(col=35), code)
    assert "    v = (((a >> 4) - b) * (int)c) >> 14;\n" in new
    assert len(fixed) == 1 and "line 3" in fixed[0]
    assert new.count("(") == new.count(")")


def test_leaves_ambiguous_or_multiline_statements_alone():
    two = "int f(int a) {\n    int v;\n    v = (a)) + 1);\n    return v;\n}\n"
    assert _drop_stray_parens(ERR.format(col=12), two) == (two, [])
    multi = "int f(int a) {\n    int v = (a +\n        1)) >> 2;\n    return v;\n}\n"
    assert _drop_stray_parens(ERR.format(col=11), multi) == (multi, [])
    other = "int f(int a) {\n    int v;\n    v = (a)) >> 2;\n}\n"
    assert _drop_stray_parens("/w/drv.c:3:5: error: expected ‘)’ before ‘;’ token\n", other) == (other, [])
