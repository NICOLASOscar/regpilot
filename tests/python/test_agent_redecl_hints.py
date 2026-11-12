from regpilot.agent import _stall_hints

VAR = """bme280.c:86:13: error: conflicting types for ‘var1’; have ‘int64_t’ {aka ‘long int’}
   86 |     int64_t var1 = ((int64_t)dev->t_fine / 2) - 64000;
bme280.c:78:13: note: previous definition of ‘var1’ with type ‘int32_t’ {aka ‘int’}
bme280.c:87:13: error: conflicting types for ‘var2’; have ‘int64_t’ {aka ‘long int’}
bme280.c:79:13: note: previous definition of ‘var2’ with type ‘int32_t’ {aka ‘int’}
"""
FUNC = """sx1272.c:40:5: error: conflicting types for ‘sx1272_init’; have ‘int(sx1272_dev_t *)’
sx1272.h:20:5: note: previous declaration of ‘sx1272_init’ with type ‘int(sx1272_dev_t *, int)’
"""


def test_redeclared_local_variable():
    h = _stall_hints(VAR, "bme280")
    assert "SAME local variable" in h and "'var1' at line 78" in h and "line 86" in h
    assert "compensate_P" in h and "signature differs" not in h


def test_function_conflict_keeps_signature_hint():
    h = _stall_hints(FUNC, "sx1272")
    assert "signature differs" in h and "SAME local variable" not in h


def test_paren_hint_counts_missing_close():
    from regpilot.agent import _paren_hints
    code = "int f(int a) {\n    int x = ((a + 1) *\n        (a - 2);\n    return x;\n}\n"
    err = "drv.c:3:15: error: expected ‘)’ before ‘;’ token\n"
    h = _paren_hints(err, code)
    assert "Lines 2-3" in h and "opens 3 '(' but closes only 2" in h
    assert _paren_hints("drv.c:4:5: error: expected ‘;’ before ‘}’ token\n", code) == ""


def test_paren_hint_counts_extra_close():
    from regpilot.agent import _paren_hints
    code = "int f(int a) {\n    int x;\n    x = ((a + 1) * 2)) >> 3;\n    return x;\n}\n"
    err = "drv.c:3:22: error: expected ‘;’ before ‘)’ token\n"
    h = _paren_hints(err, code)
    assert "Lines 3-3" in h and "closes 3 ')' but opens only 2" in h
    assert "column 22" in h
