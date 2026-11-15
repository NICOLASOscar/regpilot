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


def test_index_map_flags_a_mask_that_drops_register_bits():
    # bme280-20261114-000349 (mac) attempts 4-8: right registers and shifts, but 0xE4 and 0xE6
    # (whole bytes in the table) masked to a nibble; no note came for five attempts.
    from regpilot.agent import _index_map_hints
    rows = [("0x88 / 0x89", "dig_T1", "[7:0] / [15:8]", "unsigned short"),
            ("0xE4 / 0xE5[3:0]", "dig_H4", "[11:4] / [3:0]", "signed short"),
            ("0xE5[7:4] / 0xE6", "dig_H5", "[3:0] / [11:4]", "signed short")]
    code = ("int f(dev_t *dev) {\n  uint8_t b[2], buf2[7];\n"
            "  hal_i2c_read(dev->addr, 0x88, b, 2);\n"
            "  hal_i2c_read(dev->addr, 0xE1, buf2, 7);\n"
            "  dev->calib.dig_T1 = ((uint16_t)b[1] & 0xFF) << 8 | (b[0] & 0xFF);\n"
            "  dev->calib.dig_H4 = ((buf2[3] & 0x0F) << 4) | (buf2[4] & 0x0F);\n"
            "  dev->calib.dig_H5 = ((int16_t)(buf2[5] & 0x0F) << 4) | (buf2[4] >> 4);\n  return 0;\n}\n")
    h = _index_map_hints(code, rows, "")
    assert "Write: dig_H4 = (int16_t)(((int8_t)buf2[3] * 16) | (buf2[4] & 0xF));" in h
    assert "Write: dig_H5 = (int16_t)(((int8_t)buf2[5] * 16) | ((buf2[4] >> 4) & 0xF));" in h
    assert "dig_T1" not in h          # a mask keeping the whole byte is fine
    # bme280-20261114-013437 (mac): flagged with the rewrite alone, the mask stayed for five
    # attempts; the note now names the byte, the bits the table takes and the mask to remove
    assert ("buf2[3] is register 0xE4: the field takes its bits [7:0] (the whole byte), "
            "your code keeps only bits [3:0], so remove '& 0x0F'. Write: dig_H4") in h
    assert "buf2[5] is register 0xE6" in h and "buf2[4] is register" not in h
    wide = code.replace("(buf2[4] & 0x0F)", "(buf2[4] & 0x1F)").replace("(buf2[3] & 0x0F)", "buf2[3]")
    h = _index_map_hints(wide, rows, "")
    assert "Write: dig_H4" in h                                  # keeps a bit of dig_H5
    assert "buf2[4] is register 0xE5: the field takes its bits [3:0], your code keeps bits [4:0]. " in h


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


def test_index_map_follows_a_buffer_refilled_by_several_reads():
    # bme280-20261113-220058 (mac): one buf refilled from three addresses made the whole map
    # vanish, so the swapped words and stale bytes were never pointed out.
    from regpilot.agent import _buffer_regs, _index_map_hints
    rows = [("0x88 / 0x89", "dig_T1", "[7:0] / [15:8]", "unsigned short"),
            ("0x8E / 0x8F", "dig_P1", "[7:0] / [15:8]", "unsigned short"),
            ("0x98 / 0x99", "dig_P6", "[7:0] / [15:8]", "signed short"),
            ("0xE1 / 0xE2", "dig_H2", "[7:0] / [15:8]", "signed short")]
    code = ("int f(dev_t *dev) {\n  uint8_t buf[26];\n"
            "  hal_i2c_read(dev->addr, 0x88, buf, 26);\n"
            "  dev->calib.dig_T1 = (buf[0] << 8) | buf[1];\n"
            "  hal_i2c_read(dev->addr, 0x8E, buf, 10);\n"
            "  dev->calib.dig_P1 = (buf[0] << 8) | buf[1];\n"
            "  dev->calib.dig_P6 = buf[10] | (buf[11] << 8);\n"
            "  hal_i2c_read(dev->addr, 0xE1, buf, 7);\n"
            "  dev->calib.dig_H2 = buf[0] | (buf[1] << 8);\n  return 0;\n}\n")
    h = _index_map_hints(code, rows, "")
    assert "Write: dig_T1 = (uint16_t)((buf[1] << 8) | buf[0]);" in h   # 0x88/0x89 at that point
    assert "Write: dig_P1 = (uint16_t)((buf[1] << 8) | buf[0]);" in h   # 0x8E/0x8F after the refill
    # bytes past the 10-byte refill still hold the first read
    assert "buf[10] = register 0x92; buf[11] = register 0x93" in h
    assert "buf[0..9] = 0x8E..0x97, buf[10..25] = 0x92..0xA1" in h
    assert "0x98 = buf[16], 0x99 = buf[17]" in h
    assert "dig_H2" not in h          # correct after the third read
    regs, _ = _buffer_regs(code, {})  # callers that look at a whole body keep the old rule
    assert "buf" not in regs


def test_register_reads_ignore_comment_arithmetic():
    from regpilot.agent import _register_reads
    code = ("int f(void) {\n  uint8_t b[26];\n  hal_i2c_read(0x76, 0x88, b, 26);\n"
            "  x = b[2]; // 0xA1 - 0x88 = 19, so b[19]\n  return 0;\n}\n")
    assert _register_reads(code) == [(0x88, 26)]


def test_index_map_gives_the_rewrite_when_the_wrong_bytes_are_used():
    # bme280-20261114-022351 (mac): told only where 0x8E/0x8F were, the model took the right
    # bytes two attempts later and MSB-first; the expression must come with the byte map
    from regpilot.agent import _index_map_hints
    rows = [("0x8E / 0x8F", "dig_P1", "[7:0] / [15:8]", "unsigned short"),
            ("0xA1", "dig_H1", "[7:0]", "unsigned char"),
            ("0xE5[7:4] / 0xE6", "dig_H5", "[3:0] / [11:4]", "signed short")]
    code = ("int f(dev_t *dev) {\n  uint8_t b[26], e[7], h;\n"
            "  hal_i2c_read(dev->addr, 0x88, b, 26);\n"
            "  hal_i2c_read(dev->addr, 0xE1, e, 7);\n"
            "  hal_i2c_read(dev->addr, 0xA1, &h, 1);\n"
            "  dev->calib.dig_P1 = (uint16_t)((b[6] << 8) | b[5]);\n"
            "  dev->calib.dig_H1 = e[0];\n"
            "  dev->calib.dig_H5 = (e[3] << 4) | (e[4] >> 4);\n  return 0;\n}\n")
    h = _index_map_hints(code, rows, "")
    assert "in your buffers: 0x8E = b[6], 0x8F = b[7]. Write: dig_P1 = (uint16_t)((b[7] << 8) | b[6]);" in h
    assert "Write: dig_H1 = (uint8_t)(b[25]);" in h
    assert "Write: dig_H5 = (int16_t)(((int8_t)e[5] * 16) | ((e[4] >> 4) & 0xF));" in h
    # no expression when a register of the field was never fetched
    short = code.replace("0x88, b, 26", "0x88, b, 7").replace("  hal_i2c_read(dev->addr, 0xA1, &h, 1);\n", "")
    h = _index_map_hints(short, rows, "")
    assert "0x8F = not fetched by any of your reads" in h and "Write: dig_P1" not in h


def test_index_map_lists_every_wrong_statement():
    # bme280-20261115-112420 (mac): 15 wrong statements, the first 12 listed and fixed at
    # once, the last 3 never shown before the final attempt. All are listed; after the
    # first notes the same finding is said in fewer words, the rewrite kept.
    from regpilot.agent import _MAP_EXPLAINED, _index_map_hints
    n = 16
    rows = [(f"0x{0x88 + 2 * i:02X} / 0x{0x89 + 2 * i:02X}", f"dig_W{i}", "[7:0] / [15:8]",
             "signed short") for i in range(n)]
    code = ("int f(dev_t *dev) {\n  uint8_t b[40];\n  hal_i2c_read(dev->addr, 0x88, b, 40);\n"
            + "".join(f"  dev->calib.dig_W{i} = (int16_t)(b[{2 * i + 1}] | (b[{2 * i + 2}] << 8));\n"
                      for i in range(n))
            + "  return 0;\n}\n")
    h = _index_map_hints(code, rows, "")
    for i in range(n):
        assert f"Write: dig_W{i} = (int16_t)((b[{2 * i + 1}] << 8) | b[{2 * i}]);" in h
    assert h.count("(your reads: b = 0x88..0xAF)") == _MAP_EXPLAINED
    last = next(l for l in h.split("\n") if l.startswith(f"- dig_W{n - 1} "))
    assert "uses b[31] = register 0xA7; b[32] = register 0xA8" in last
    assert "the table puts it at 0xA6 = b[30], 0xA7 = b[31]." in last


def test_index_map_flags_a_wrong_field_the_driver_never_assigns():
    # bme280-20261115-114709 (mac) attempts 6-7: bme280_init dropped the dig_H2/dig_H3
    # statements, the fields stayed 0 ("got 0 0 want 362 0") and no statement-based note
    # could fire - there was no statement to map.
    from regpilot.agent import _index_map_hints
    rows = [("0xE1 / 0xE2", "dig_H2", "[7:0] / [15:8]", "signed short"),
            ("0xE2", "dig_H3", "[7:0]", "unsigned char")]
    code = ("int f(dev_t *dev) {\n  uint8_t buf2[7];\n"
            "  hal_i2c_read(dev->addr, 0xE1, buf2, 7);\n"
            "  dev->calib.dig_H3 = buf2[1];\n  return 0;\n}\n")
    h = _index_map_hints(code, rows, "", {"dig_H2", "dig_H3"})
    assert "dig_H2" in h and "NEVER assigns" in h
    assert "The table puts dig_H2 at 0xE1 / 0xE2; in your buffers: 0xE1 = buf2[0], 0xE2 = buf2[1]." in h
    assert "Write: dig_H2 = (int16_t)((buf2[1] << 8) | buf2[0]);" in h
    assert "dig_H3" not in h                    # assigned (from the right byte here)
    assert _index_map_hints(code, rows, "") == ""   # without the failing names, silent


def test_index_map_never_assigns_without_a_read_for_the_register():
    from regpilot.agent import _index_map_hints
    rows = [("0xE1 / 0xE2", "dig_H2", "[7:0] / [15:8]", "signed short")]
    code = ("int f(dev_t *dev) {\n  uint8_t b[26];\n"
            "  hal_i2c_read(dev->addr, 0x88, b, 26);\n  return 0;\n}\n")
    h = _index_map_hints(code, rows, "", {"dig_H2"})
    assert "NEVER assigns" in h and "0xE1 = not fetched by any of your reads" in h
    assert "Write:" not in h                    # no expression without the bytes


@pytest.mark.skipif(not PAGES, reason="datasheet pages not extracted")
def test_layout_says_when_a_wrong_field_is_never_assigned():
    # bme280-20261115-114709 (mac) attempts 6-8: "dig_H2/H3: got 0 0 want 362 0" - the token
    # is dig_H2 only, the suffixed dig_H3 must be caught too.
    out = "  FAIL test_calibration_words:88: dig_H2/H3: got 0 0 want 362 0\n"
    code = ("int bme280_init(bme280_dev_t *dev, uint8_t addr) {\n  uint8_t buf2[7];\n"
            "  hal_i2c_read(addr, 0xE1, buf2, 7);\n  return 0;\n}\n")
    h = _layout_hints(out, code, "bme280", _Cfg())
    assert "NEVER assigns" in h
    assert "dig_H2" in h and "dig_H3" in h
