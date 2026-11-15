from pathlib import Path

import pytest

from regpilot.agent import _raw_data_hints

PAGES = [p for p in (Path("data/pages/bme280.json"), Path.home() / "regpilot/data/pages/bme280.json") if p.exists()]
FAIL = "  FAIL check_measurement:148: raw T=519888: temperature -1296, want 2039 (0.01 degC)\n"


class _Cfg:
    def path(self, key):
        return PAGES[0].parent.parent


def _driver(t: str, p: str) -> str:
    return ("int bme280_read(bme280_dev_t *dev, bme280_data_t *out) {\n"
            "    uint8_t buf[8];\n"
            "    if (hal_i2c_read(dev->i2c_addr, 0xF7, buf, 8) != 0) return BME280_E_BUS;\n"
            f"    int32_t adc_T = (buf[{t}] << 12) | (buf[{t}+1] << 4);\n".replace(f"{t}+1", str(int(t) + 1))
            + f"    int32_t adc_P = (buf[{p}] << 12) | (buf[{int(p) + 1}] << 4);\n"
            "    uint32_t adc_H = (buf[6] << 8) | buf[7];\n"
            "    return 0;\n}\n")


@pytest.mark.skipif(not PAGES, reason="datasheet pages not extracted")
def test_raw_value_built_from_other_quantity_bytes_is_flagged():
    # pc1050ti bme280-20261113-142556 attempts 6-8: adc_T from 0xF7.. (the raw pressure)
    h = _raw_data_hints(FAIL, _driver("0", "3"), "bme280", _Cfg())
    assert "0xFA: MSB part ut[19:12] of the raw temperature" in h
    assert "adc_T" in h and "WRONG: none of these bytes is the raw temperature" in h
    assert "raw temperature = ((int32_t)buf[3] << 12)" in h


@pytest.mark.skipif(not PAGES, reason="datasheet pages not extracted")
def test_raw_data_silent_when_bytes_match_or_values_ok():
    assert _raw_data_hints(FAIL, _driver("3", "0"), "bme280", _Cfg()) == ""
    assert _raw_data_hints("[PASS] read_compensation\n", _driver("0", "3"), "bme280", _Cfg()) == ""


@pytest.mark.skipif(not PAGES, reason="datasheet pages not extracted")
def test_raw_data_names_registers_never_read():
    code = ("int bme280_read(bme280_dev_t *dev, bme280_data_t *out) {\n"
            "    uint8_t b[5];\n    hal_i2c_read(dev->i2c_addr, 0xFA, b, 5);\n"
            "    uint8_t raw_press_lsb = b[2];\n    return 0;\n}\n")
    h = _raw_data_hints(FAIL, code, "bme280", _Cfg())
    assert "never fill 0xF7, 0xF8, 0xF9" in h and "raw pressure" in h


@pytest.mark.skipif(not PAGES, reason="datasheet pages not extracted")
def test_raw_data_gives_burst_expressions_when_registers_are_unread():
    # mac bme280-20261115-103603 attempt 6: one byte read at 0xF7, raw values taken from
    # buf[0..5]; attempt 7 then did the burst read but took adc_T from the pressure bytes
    code = ("static int rd(uint8_t a, uint8_t reg, uint8_t *v) { return hal_i2c_read(a, reg, v, 1); }\n"
            "int bme280_read(bme280_dev_t *dev, bme280_data_t *out) {\n"
            "    uint8_t buf[8];\n    if (rd(dev->i2c_addr, 0xF7, buf) != 0) return BME280_E_BUS;\n"
            "    uint8_t raw_temp_msb = buf[0];\n    return 0;\n}\n")
    h = _raw_data_hints(FAIL, code, "bme280", _Cfg())
    assert "After ONE read of 8 bytes starting at 0xF7 into uint8_t buf[8]" in h
    assert "the raw temperature = ((int32_t)buf[3] << 12) | ((int32_t)buf[4] << 4) | (int32_t)(buf[5] >> 4);" in h
    assert "the raw pressure = ((int32_t)buf[0] << 12)" in h
    assert "the raw humidity = ((int32_t)buf[6] << 8) | (int32_t)buf[7];" in h
    assert "With your reads" not in h


@pytest.mark.skipif(not PAGES, reason="datasheet pages not extracted")
def test_raw_data_burst_expressions_absent_when_all_registers_are_read():
    h = _raw_data_hints(FAIL, _driver("0", "3"), "bme280", _Cfg())
    assert "With your reads, the raw temperature" in h and "After ONE read" not in h
