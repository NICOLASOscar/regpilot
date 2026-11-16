"""Lot B (campaign #4, 0/66): invented struct members, 32-bit shift overflow, out-of-bounds
calibration indexes, unbounded polling loops. One positive + one near-miss negative each."""
from pathlib import Path

import pytest

from regpilot.agent import (ROOT, _bounds_hints, _buffer_regs, _drop_invented_stores,
                            _member_hints, _mock_flag_sets, _poll_loops, _shift_overflow_hints,
                            _timeout_report)

REF = Path.home() / "regpilot/private/reference"
SX_H = (ROOT / "specs/sx1272.h").read_text()
BME_H = (ROOT / "specs/bme280.h").read_text()
PAGES = [p for p in (ROOT / "data/pages/bme280.json", Path.home() / "regpilot/data/pages/bme280.json")
         if p.exists()]


class _Cfg:
    def path(self, key):
        return PAGES[0].parent.parent


# 1. invented struct members ---------------------------------------------------------------
LNA = """#include "sx1272.h"
int sx1272_set_lna(sx1272_dev_t *dev, uint8_t gain) {
    if (wr(SX1272_REG_LNA, (uint8_t)(gain << 5)) != 0) return SX1272_E_BUS;
    dev->gain = gain;
    return SX1272_OK;
}
int sx1272_rx(sx1272_dev_t *dev, sx1272_rx_t *rx) {
    rx->size = 3;   /* invented */
    rx->len = 3;
    return 0;
}
"""


def test_invented_member_store_is_removed_with_a_note():
    new, notes = _drop_invented_stores(LNA, SX_H)
    assert "dev->gain" not in new and "rx->size" not in new
    assert "rx->len = 3;" in new and "wr(SX1272_REG_LNA" in new
    assert notes[0] == "line 4: `dev->gain = gain;` (sx1272_dev_t has no member `gain`)"
    assert "sx1272_rx_t has no member `size`" in notes[1]


def test_reads_real_members_calls_and_braceless_bodies_are_kept():
    code = LNA.replace("    dev->gain = gain;\n",
                       "    if (gain > 7)\n        dev->gain = gain;\n"
                       "    dev->rssi = rd(SX1272_REG_RSSI_VALUE, &v);\n"
                       "    int g = dev->gain;\n    dev->op_mode = gain;\n")
    new, notes = _drop_invented_stores(code, SX_H)
    assert [n for n in notes if "dev->" in n] == []          # only rx->size goes
    assert "int g = dev->gain;" in new and "dev->rssi = rd(" in new and "dev->op_mode = gain;" in new


def test_nested_member_path_is_walked():
    code = ("int bme280_set_config(bme280_dev_t *dev, uint8_t t, uint8_t p, uint8_t h, uint8_t m) {\n"
            "    dev->calib.dig_H7 = h;\n    dev->calib.dig_H6 = h;\n    return 0;\n}\n")
    new, notes = _drop_invented_stores(code, BME_H)
    assert len(notes) == 1 and "bme280_calib_t has no member `dig_H7`" in notes[0]
    assert "dig_H6 = h" in new


def test_member_hint_lists_real_members_and_says_never_store():
    err = "x.c:4:8: error: ‘sx1272_dev_t’ has no member named ‘gain’\n"
    h = _member_hints(err, "sx1272")[0]
    assert "Its ONLY members are: bandwidth, coding_rate" in h and "fifo_rx_base" in h
    assert "never store a parameter in the struct" in h and "local variable" in h
    assert _member_hints("x.c:4:8: error: ‘gain’ undeclared\n", "sx1272") == []


# 2. shift overflow ---------------------------------------------------------------------------
PRESS = """int bme280_read(bme280_dev_t *dev, bme280_data_t *out) {
    int32_t adc_P = 5, var1_p = 3;
    int64_t var2_p = 0;
    int32_t p_raw = 1048576 - adc_P;
    int64_t p = (((p_raw<<31) - var2_p) * 3125) / var1_p;
    return (int)p;
}
"""
P_FAIL = "  FAIL check_measurement:40: raw P=415148: pressure 966004523, want 22523315 (Q24.8 Pa)\n"


def test_shift_of_a_32bit_variable_is_flagged_on_a_value_fail():
    h = _shift_overflow_hints(P_FAIL, PRESS)
    assert "line 5: `int64_t p = (((p_raw<<31) - var2_p) * 3125) / var1_p;`" in h
    assert "`p_raw` is declared `int32_t` (32 bits) in bme280_read()" in h
    assert "exceeds 32 bits" in h and "((int64_t)p_raw) << 31" in h and "bme280" not in h.split("in bme280_read")[0]


def test_shift_hint_near_misses():
    wide = PRESS.replace("int32_t p_raw", "int64_t p_raw")
    assert _shift_overflow_hints(P_FAIL, wide) == ""                       # 64-bit operand
    assert _shift_overflow_hints("  FAIL test_init:3: chip id not checked\n", PRESS) == ""   # no value
    small = PRESS.replace("p_raw<<31", "p_raw<<12")                         # < 16-bit shift
    assert _shift_overflow_hints(P_FAIL, small) == ""
    hum = ("int f(bme280_dev_t *dev) {\n    int32_t v = 1;\n"
           "    v = (((int32_t)dev->calib.dig_H4) << 20) + v;\n    return v;\n}\n")
    assert _shift_overflow_hints(P_FAIL, hum) == ""                         # datasheet humidity: fits
    assert "cast to `int32_t`" in _shift_overflow_hints(P_FAIL, hum.replace("<< 20", "<< 35"))


def test_reference_drivers_trigger_neither_repair_nor_shift_hint():
    for name, hdr in (("bme280.c", BME_H), ("sx1272.c", SX_H)):
        if (REF / name).exists():
            code = (REF / name).read_text()
            assert _drop_invented_stores(code, hdr) == (code, [])
            assert _shift_overflow_hints(P_FAIL, code) == ""


# 3. out-of-bounds calibration index ----------------------------------------------------------
CAL = """int bme280_init(bme280_dev_t *dev, uint8_t i2c_addr) {
    uint8_t calib_data[26];
    uint8_t calib_data2[7];
    hal_i2c_read(i2c_addr, 0x88, calib_data, sizeof(calib_data));
    hal_i2c_read(i2c_addr, 0xE1, calib_data2, sizeof calib_data2);
    dev->calib.dig_H2 = (int16_t)(calib_data2[0] | (calib_data2[1] << 8));
    dev->calib.dig_H6 = (int8_t)calib_data2[7];
    return 0;
}
"""
OOB = "/w/bme280.c:7:5: runtime error: index 7 out of bounds for type 'uint8_t [7]'\n"


def test_sizeof_length_is_understood_by_the_buffer_map():
    regs, sizes = _buffer_regs(CAL, {})
    assert regs["calib_data2"][6] == 0xE7 and sizes["calib_data2"] == 7 and sizes["calib_data"] == 26


@pytest.mark.skipif(not PAGES, reason="datasheet pages not extracted")
def test_oob_gives_register_map_and_field_home_without_enlarging():
    h = _bounds_hints(OOB, CAL, "bme280", _Cfg())
    assert "calib_data2[i] = register 0xE1+i" in h and "calib_data2[7] would be register 0xE8" in h
    assert "dig_H6 at 0xE7: register 0xE7 = calib_data2[6]" in h
    assert "Do NOT enlarge the buffer" in h and "enlarge the buffer AND" not in h


@pytest.mark.skipif(not PAGES, reason="datasheet pages not extracted")
def test_oob_field_one_past_a_short_block_read_asks_for_the_datasheet_length():
    code = CAL.replace("calib_data[26]", "calib_data[25]").replace(
        "(int8_t)calib_data2[7]", "calib_data2[0]").replace(
        "    return 0;", "    dev->calib.dig_H1 = calib_data[25];\n    return 0;")
    out = "/w/bme280.c:8:5: runtime error: index 25 out of bounds for type 'uint8_t [25]'\n"
    h = _bounds_hints(out, code, "bme280", _Cfg())
    assert "read that whole block (26 bytes" in h and "take 0xA1 from calib_data[25]" in h
    assert "Do NOT enlarge" not in h


def test_no_oob_no_hint():
    assert _bounds_hints("RESULT 7/8 tests passed (40/43 checks)\n", CAL, "bme280", None) == ""


# 4. hangs ------------------------------------------------------------------------------------
HANG = """#include "sx1272.h"
int sx1272_tx(sx1272_dev_t *dev, const uint8_t *data, uint8_t len) {
    uint8_t irq_flags = 0;
    wr(SX1272_REG_OP_MODE, 0x80 | SX1272_MODE_TX);
    do {
        rd(SX1272_REG_IRQ_FLAGS_MASK, &irq_flags);
    } while (!(irq_flags & SX1272_IRQ_TX_DONE));
    return 0;
}
"""


def test_mock_facts_are_parsed_from_the_mock_source():
    sets = _mock_flag_sets("sx1272")
    assert ("SX1272_IRQ_TX_DONE", "SX1272_REG_IRQ_FLAGS", "SX1272_MODE_TX") in sets
    assert _mock_flag_sets("bme280") == []


def test_hang_quotes_do_while_poll_and_names_the_register_the_mock_sets():
    out = _timeout_report("[PASS] init_ok_and_chip_id\n", HANG, "sx1272")
    assert "sx1272_tx() at sx1272.c:5: do { ... } while (!(irq_flags & SX1272_IRQ_TX_DONE));" in out
    assert "no iteration bound" in out and "return an error/timeout code" in out
    assert "SX1272_IRQ_TX_DONE in SX1272_REG_IRQ_FLAGS (0x12) once the mode is set to SX1272_MODE_TX" in out
    assert "reads SX1272_REG_IRQ_FLAGS_MASK (0x11)" in out and "read SX1272_REG_IRQ_FLAGS (0x12) instead" in out


def test_bounded_poll_on_the_right_register_is_not_reported():
    ok = HANG.replace("    do {\n", "    int n = 0;\n    do {\n").replace(
        "IRQ_FLAGS_MASK", "IRQ_FLAGS").replace(
        "} while (!(irq_flags & SX1272_IRQ_TX_DONE));",
        "} while (!(irq_flags & SX1272_IRQ_TX_DONE) && ++n < 1000);")
    assert [l[4] for l in _poll_loops(ok)] == [True]
    out = _timeout_report("", ok, "sx1272")
    assert "Polling loops WITHOUT" not in out and "instead" not in out


def test_reference_sx1272_has_no_unbounded_poll():
    if (REF / "sx1272.c").exists():
        assert all(b or not regs for _, _, _, regs, b, _ in _poll_loops((REF / "sx1272.c").read_text()))
