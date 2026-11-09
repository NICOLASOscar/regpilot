from regpilot.agent import _stall_hints, _struct_members

HEADER = """
typedef struct {
    uint8_t addr;      /* I2C address */
    int32_t t_fine;    // internal
    uint8_t buf[4];
    uint8_t *data;
} foo_dev_t;
"""


def test_struct_members_parsed_from_header():
    assert _struct_members(HEADER, "foo_dev_t") == ["addr", "t_fine", "buf", "data"]
    assert _struct_members(HEADER, "bar_t") == []


def test_unknown_member_lists_real_fields_from_spec():
    err = "x.c:71:22: error: ‘sx1272_dev_t’ has no member named ‘addr’\n"
    hints = _stall_hints(err, "sx1272")
    assert "sx1272_dev_t has NO member addr" in hints
    assert "frequency" in hints and "op_mode" in hints   # real fields from specs/sx1272.h
    assert "wr(reg, v)" in hints                           # SPI: no device address


def test_value_passed_as_hal_buffer_points_to_helpers():
    err = ("x.c:74:25: error: passing argument 2 of ‘hal_spi_write’ makes pointer from "
           "integer without a cast [-Wint-conversion]\n")
    hints = _stall_hints(err, "sx1272")
    assert "POINTER" in hints and "static int wr(uint8_t reg, uint8_t v)" in hints


def test_no_hint_for_clean_output():
    assert _stall_hints("RESULT 10/10 passed", "sx1272") == ""


PREV = """#include "foo.h"
#define REG_A 0x01
#define REG_B 0x02 // p. 3
static int helper(uint8_t v) { return wr(REG_A, v); }
int foo_init(foo_dev_t *dev) {
    if (!dev) { return -1; }   /* } in comment */
    const char *s = "}";
    return helper(s[0]);
}
int foo_read(foo_dev_t *dev) { return 0; }
"""


def test_func_defs_brace_matched():
    from regpilot.agent import _func_defs
    defs = _func_defs(PREV)
    assert list(defs) == ["helper", "foo_init", "foo_read"]
    assert defs["foo_init"].endswith("return helper(s[0]);\n}")


def test_restore_dropped_functions_with_their_deps():
    from regpilot.agent import _func_defs, _restore_missing
    new = '#include "foo.h"\nint foo_read(foo_dev_t *dev) { return 1; }\n'
    code, restored = _restore_missing(new, PREV, ["foo_init", "foo_read"])
    assert restored == ["foo_init"]
    defs = _func_defs(code)
    assert defs["foo_read"] == "int foo_read(foo_dev_t *dev) { return 1; }"   # new one kept
    assert "helper" in defs and "#define REG_A 0x01" in code and "REG_B" not in code
    assert "wr(" in code and "static int wr" not in code
    assert _restore_missing(PREV, PREV, ["foo_init", "foo_read"]) == (PREV, [])


PROTOS = {
    "foo_set": "int foo_set(foo_dev_t *dev, uint8_t mode);",
    "foo_tx": "int foo_tx(foo_dev_t *dev, const uint8_t *data, uint8_t len);",
    "foo_irq": "uint8_t foo_irq(foo_dev_t *dev);",
}


def test_fix_signatures_retypes_same_shape_keeps_names():
    from regpilot.agent import _fix_signatures
    code = ("foo_status_t foo_set(foo_dev_t* d, int m) {\n    return foo_tx(d, 0, m);\n}\n"
            "static int foo_irq(foo_dev_t *dev);\n"
            "int foo_tx(foo_dev_t *dev, uint8_t *buf,\n           int n) { return 0; }\n")
    out, fixed = _fix_signatures(code, PROTOS)
    assert fixed == ["foo_irq", "foo_set", "foo_tx"]
    assert "int foo_set(foo_dev_t *d, uint8_t m) {\n    return foo_tx(d, 0, m);" in out
    assert "uint8_t foo_irq(foo_dev_t *dev);" in out
    assert "int foo_tx(foo_dev_t *dev, const uint8_t *buf, uint8_t n) {" in out


def test_fix_signatures_leaves_real_shape_differences_to_the_model():
    from regpilot.agent import _fix_signatures
    code = ("void foo_irq(foo_dev_t *dev) { }\n"          # void vs value return
            "int foo_set(foo_dev_t *dev) { return 0; }\n"  # missing parameter
            "int foo_tx(foo_dev_t *dev, uint8_t d, uint8_t len) { return 0; }\n"  # value vs pointer
            "int foo_set(foo_dev_t *dev, uint8_t mode);\n")  # already exact
    assert _fix_signatures(code, PROTOS) == (code, [])
