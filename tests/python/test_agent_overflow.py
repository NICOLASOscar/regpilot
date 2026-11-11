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
