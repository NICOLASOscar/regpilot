from regpilot.agent import _byte_helpers, _inject_helpers, _widen_byte_calls

ERR = "/w/bme280.c:19:9: error: too many arguments to function ‘rd’; expected 3, have 4\n"


def test_rewrites_rd_with_length_to_hal_block_read():
    body = ("int f(uint8_t a) {\n    uint8_t id, buf[26];\n"
            "    if (rd(a, 0xD0, &id) != 0) return 1;\n"
            "    if (rd(a, 0x88, buf, sizeof(buf)) != 0) return 1;\n    return 0;\n}\n")
    code = _inject_helpers('#include "bme280.h"\n' + body, "bme280")
    new, fixed = _widen_byte_calls(ERR, code, "bme280")
    assert "hal_i2c_read(a, 0x88, buf, sizeof(buf))" in new
    assert "rd(a, 0xD0, &id)" in new            # correct single-byte call untouched
    assert _byte_helpers("bme280").splitlines()[1] in new   # helper definition untouched
    assert fixed == ["rd(a, 0x88, buf, sizeof(buf)) -> hal_i2c_read(a, 0x88, buf, sizeof(buf))"]


def test_leaves_model_defined_helpers_and_other_errors_alone():
    own = ('#include "bme280.h"\nstatic int rd(uint8_t r, uint8_t *v) { return 0; }\n'
           "int f(void) { uint8_t b[2]; return rd(1, 2, b, 2); }\n")
    assert _widen_byte_calls(ERR, own, "bme280") == (own, [])
    code = _inject_helpers('#include "bme280.h"\nint f(void) { uint8_t b[2]; return rd(1, 2, b, 2); }\n',
                           "bme280")
    assert _widen_byte_calls("error: something else\n", code, "bme280") == (code, [])
