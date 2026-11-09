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
