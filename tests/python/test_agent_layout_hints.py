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
    assert "0xA1  dig_H1" in h and "0xE7  dig_H6" in h
    assert "0x88..0xA1 (26 bytes)" in h and "0xE1..0xE7 (7 bytes)" in h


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
