from pathlib import Path

import pytest

from regpilot.agent import _layout_hints

PAGES = [p for p in (Path("data/pages/bme280.json"), Path.home() / "regpilot/data/pages/bme280.json") if p.exists()]


class _Cfg:
    def path(self, key):
        return PAGES[0].parent.parent


@pytest.mark.skipif(not PAGES, reason="datasheet pages not extracted")
def test_layout_quotes_trimming_table_in_two_blocks():
    out = "  FAIL calibration: dig_H2 got 28520 want 26735\n"
    h = _layout_hints(out, "", "bme280", _Cfg())
    assert "0xE1 / 0xE2  dig_H2" in h                 # the wrong field's row
    assert "0x88..0xA1 (26 bytes)" in h and "0xE1..0xE7 (7 bytes)" in h


@pytest.mark.skipif(not PAGES, reason="datasheet pages not extracted")
def test_layout_quotes_only_wrong_rows_when_few_fields_fail():
    # bme280-20261113-165431 (mac): the full 18-row table, quoted for 3 wrong fields, pushed
    # the REFERENCE FORMULAS listing out of every feedback under the context budget.
    out = ("  FAIL test_calibration_words:87: dig_H1: got 0 want 75 (register 0xA1)\n"
           "  FAIL test_calibration_words:90: dig_H4: got 48 want 313\n")
    h = _layout_hints(out, "", "bme280", _Cfg())
    assert "0xA1  dig_H1" in h and "dig_H4 [11:4]" in h
    assert "dig_T1" not in h and "dig_H6" not in h
    assert "your other 16 fields are right" in h
    assert "0x88..0xA1 (26 bytes)" in h and "0xE1..0xE7 (7 bytes)" in h


@pytest.mark.skipif(not PAGES, reason="datasheet pages not extracted")
def test_layout_quotes_full_table_when_most_fields_fail():
    out = "".join(f"  FAIL calibration: dig_{f}: got 1 want 2\n"
                  for f in ["T1", "T2", "T3", "P1", "P2", "P3", "P4", "P5", "P6", "P7"])
    h = _layout_hints(out, "", "bme280", _Cfg())
    assert "0xA1  dig_H1" in h and "0xE7  dig_H6" in h and "fields are right" not in h


@pytest.mark.skipif(not PAGES, reason="datasheet pages not extracted")
def test_layout_silent_on_unrelated_failure():
    assert _layout_hints("  FAIL soft_reset: wrote 0x00 want 0xB6\n", "", "bme280", _Cfg()) == ""


def test_index_map_names_the_register_each_byte_holds():
    from regpilot.agent import _index_map_hints
    rows = [("0xA1", "dig_H1", "[7:0]", "unsigned char"),
            ("0xE1 / 0xE2", "dig_H2", "[7:0] / [15:8]", "signed short")]
    code = ("int f(dev_t *dev) {\n  uint8_t buf[26];\n"
            "  hal_i2c_read(dev->addr, 0x88, buf, 26);\n"
            "  dev->calib.dig_H1 = buf[24];\n"
            "  dev->calib.dig_H2 = buf[25] | (buf[26] << 8);\n  return 0;\n}\n")
    h = _index_map_hints(code, rows, "")
    assert "buf[24] = register 0xA0" in h and "dig_H1 at 0xA1" in h
    assert "buf[26] = nothing" in h and "dig_H2 at 0xE1 / 0xE2" in h
    ok = code.replace("buf[24]", "buf[25]").replace(
        "dev->calib.dig_H2 = buf[25] | (buf[26] << 8);", "")
    assert _index_map_hints(ok, rows, "") == ""


def test_index_map_flags_swapped_bit_positions_and_gives_rewrite():
    from regpilot.agent import _index_map_hints
    rows = [("0x88 / 0x89", "dig_T1", "[7:0] / [15:8]", "unsigned short"),
            ("0xE4 / 0xE5[3:0]", "dig_H4", "[11:4] / [3:0]", "signed short"),
            ("0xE5[7:4] / 0xE6", "dig_H5", "[3:0] / [11:4]", "signed short")]
    code = ("int f(dev_t *dev) {\n  uint8_t b[2], e[3];\n"
            "  hal_i2c_read(dev->addr, 0x88, b, 2);\n"
            "  hal_i2c_read(dev->addr, 0xE4, e, 3);\n"
            "  dev->calib.dig_T1 = (b[0] << 8) | b[1];\n"
            "  dev->calib.dig_H4 = (e[1] << 8) | e[0];\n"
            "  dev->calib.dig_H5 = (e[2] << 4) | (e[1] >> 4);\n  return 0;\n}\n")
    h = _index_map_hints(code, rows, "")
    assert "Write: dig_T1 = (uint16_t)((b[1] << 8) | b[0]);" in h
    assert "Write: dig_H4 = (int16_t)(((int8_t)e[0] * 16) | (e[1] & 0xF));" in h
    assert "dig_H5" not in h          # already correct
    ok = code.replace("(b[0] << 8) | b[1]", "b[0] | ((uint16_t)b[1] << 8)").replace(
        "(e[1] << 8) | e[0]", "(e[0] << 4) | (e[1] & 0x0F)")
    assert _index_map_hints(ok, rows, "") == ""


def test_index_map_evaluates_constant_index_and_names_where_registers_are():
    from regpilot.agent import _index_map_hints
    rows = [("0xA1", "dig_H1", "[7:0]", "unsigned char"),
            ("0x98 / 0x99", "dig_P6", "[7:0] / [15:8]", "signed short")]
    code = ("int f(dev_t *dev) {\n  uint8_t b1[26], b2[10];\n"
            "  hal_i2c_read(dev->addr, 0x88, b1, 26);\n"
            "  hal_i2c_read(dev->addr, 0x8E, b2, 10);\n"
            "  dev->calib.dig_H1 = b1[0x8A - 0x88];\n"
            "  dev->calib.dig_P6 = b2[10] | (b2[11] << 8);\n  return 0;\n}\n")
    h = _index_map_hints(code, rows, "")
    assert "b1[2] = register 0x8A" in h and "0xA1 = b1[25]" in h
    assert "b2[10] = nothing" in h and "0x98 = b1[16], 0x99 = b1[17]" in h
    ok = code.replace("b1[0x8A - 0x88]", "b1[0xA1 - 0x88]").replace(
        "dev->calib.dig_P6 = b2[10] | (b2[11] << 8);", "")
    assert _index_map_hints(ok, rows, "") == ""


def test_index_map_reports_registers_no_read_fetched():
    from regpilot.agent import _index_map_hints
    rows = [("0xA1", "dig_H1", "[7:0]", "unsigned char")]
    code = ("int f(dev_t *dev) {\n  uint8_t e[7];\n"
            "  hal_i2c_read(dev->addr, 0xE1, e, 7);\n"
            "  dev->calib.dig_H1 = e[0];\n  return 0;\n}\n")
    assert "0xA1 = not fetched by any of your reads" in _index_map_hints(code, rows, "")


def test_register_reads_ignore_comment_arithmetic():
    from regpilot.agent import _register_reads
    code = ("int f(void) {\n  uint8_t b[26];\n  hal_i2c_read(0x76, 0x88, b, 26);\n"
            "  x = b[2]; // 0xA1 - 0x88 = 19, so b[19]\n  return 0;\n}\n")
    assert _register_reads(code) == [(0x88, 26)]
