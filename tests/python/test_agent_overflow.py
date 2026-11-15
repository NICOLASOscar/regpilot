from regpilot.agent import _overflow_hints


def test_32bit_product_with_big_constant_is_flagged():
    code = ("int f(void *dev, uint32_t freq_hz) {\n"
            "    uint32_t frf = freq_hz * (1U << 19) / 32000000U;\n"
            "    return frf; }\n")
    hint = _overflow_hints(code)
    assert "INTEGER OVERFLOW" in hint and "line 2" in hint and "uint64_t" in hint


def test_struct_member_typed_in_header_is_flagged():
    header = "typedef struct { uint32_t frequency; } d_t;"
    code = "int g(d_t *dev) { return dev->frequency * 0x80000 >> 8; }\n"
    assert "dev->frequency" in _overflow_hints(code, header)


def test_widened_or_small_products_are_not_flagged():
    code = ("int f(uint32_t freq_hz, uint8_t b) {\n"
            "    uint64_t frf = (uint64_t)freq_hz * (1U << 19) / 32000000U;\n"
            "    uint32_t a = freq_hz * 1000;\n"
            "    uint32_t c = b * 65536;\n"
            "    return 0; }\n")
    assert _overflow_hints(code) == ""


def test_var_times_var_with_32bit_operand_is_flagged():
    code = ("int32_t compensate(int16_t dig, int32_t var1) {\n"
            "    int32_t var2 = dig * var1;\n"
            "    return var2 + var1 * var1;\n"
            "}\n")
    hint = _overflow_hints(code)
    assert "INTEGER OVERFLOW" in hint and "line 2" in hint and "line 3" in hint and "int64_t" in hint


def test_multi_declarator_32bit_vars_are_all_known():
    code = "int32_t compensate(void) {\n    int32_t var1, var2, var3;\n    var3 = var1 * var2;\n    return var3;\n}\n"
    assert "line 3" in _overflow_hints(code)


def test_ubsan_runtime_overflow_line_is_quoted():
    code = "int f(int32_t a, int32_t b) { return a * b; }\n"
    out = ("bme280.c:1:35: runtime error: signed integer overflow: 26735 * 968083 cannot be represented "
           "in type 'int'\nRESULT 0/1 tests passed (0/1 checks)")
    hint = _overflow_hints(code, test_output=out)
    assert "line 1" in hint and "26735 * 968083" in hint and "int64_t" in hint


def test_widened_var_product_is_not_flagged():
    code = "int64_t f(int32_t a, int32_t b) { return (int64_t)a * b; }\n"
    assert _overflow_hints(code) == ""


def test_ubsan_hint_quotes_driver_line_with_widened_rewrite():
    from regpilot.agent import WRONG_MARK
    code = "int f(int32_t a, int32_t b) {\n    return a * b;\n}\n"
    out = "bme280.c:2:12: runtime error: signed integer overflow: 26735 * 968083 cannot be represented in type 'int'\n"
    hint = _overflow_hints(code, "", 2, out)
    assert WRONG_MARK in hint, hint                       # survives _fit_feedback (dropped last, not first)
    assert "return a * b;" in hint                        # quotes the driver's own statement
    assert "(int64_t)a * b" in hint                       # exact rewrite: widen the left operand
    assert "26735 * 968083" in hint


def test_ubsan_column_points_at_operator_and_member_access_survives():
    code = "int h(struct dev *d, int adc) {\n    return (adc << 14) - (d->calib.dig_H4 << 20);\n}\n"
    out = ("bme280.c:2:33: runtime error: signed integer overflow: 491520000 - -1859125248 "
           "cannot be represented in type 'int'\n")
    hint = _overflow_hints(code, "int32_t dig_H4;", 2, out)
    assert "(int64_t)" in hint and "dig_H4" in hint or "(int64_t)(adc << 14)" in hint, hint


def test_ubsan_line_that_is_blank_in_the_given_code_does_not_crash():
    # UBSan numbers the compiled file; a caller holding a shifted copy can land on a blank line
    code = "int f(int a, int b) {\n\n    return a * b;\n}\n"
    out = "x.c:2:10: runtime error: signed integer overflow: 28416 * 474547 cannot be represented in type 'int'"
    hint = _overflow_hints(code, "", 2, out)
    assert "28416 * 474547" in hint
