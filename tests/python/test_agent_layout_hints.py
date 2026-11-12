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
