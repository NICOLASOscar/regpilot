"""Lot A: sampling retry on stalls, invented-name fixes, BME280 hints, best attempt."""
import json
from pathlib import Path
from types import SimpleNamespace

from regpilot.agent import (RunResult, _case_renames, _declare_ret, _dig_h_hints,
                            _keep_best, _sampling_options, _stall_limit, _write_order_hints, ROOT)

REF = Path.home() / "regpilot/private/reference"


def cfg(temp, seed=42):
    return SimpleNamespace(temperature=temp, seed=seed, num_ctx=8192)


# 1. stall guard
def test_stall_limit_temp0_unchanged_and_sampling_allows_three():
    assert _stall_limit(cfg(0.0)) == 2
    assert _stall_limit(cfg(0.7)) == 3


def test_seed_changes_after_a_stall_only_with_sampling():
    assert _sampling_options(cfg(0.7), 2)["seed"] == 44
    assert _sampling_options(cfg(0.7))["seed"] == 42
    assert _sampling_options(cfg(0.0), 2) == _sampling_options(cfg(0.0))
    assert _sampling_options(cfg(0.0), 2)["seed"] == 42


# 2. invented names
def test_header_has_the_invented_names():
    h = (ROOT / "specs/sx1272.h").read_text()
    assert "SX1272_REG_FIFO_RX_CURRENT_ADDR   0x10" in h
    assert "SX1272_MODE_RX_CONTINUOUS SX1272_MODE_RX_CONT" in h


def test_undeclared_ret_gets_declared_in_the_right_function():
    code = ("int a(void) {\n    return 0;\n}\nint b(int x) {\n    ret = x;\n    return ret;\n}\n")
    err = ("d.c: In function ‘b’:\nd.c:5:5: error: ‘ret’ undeclared (first use in this function)\n")
    new, fixed = _declare_ret(err, code)
    assert fixed == ["b"]
    assert "int b(int x) {\n    int ret;\n    ret = x;" in new
    assert "int a(void) {\n    return 0;" in new
    assert _declare_ret("d.c: In function ‘b’:\nerror: ‘foo’ undeclared\n", code) == (code, [])


def test_case_only_typos_are_renamed():
    h = "#define SX1272_REG_FR_LSB 0x08\n"
    assert _case_renames(["SX1272_REG_FR_LsB"], h) == {"SX1272_REG_FR_LsB": "SX1272_REG_FR_LSB"}
    assert _case_renames(["SX1272_REG_FR_LSB", "other"], h) == {}


# 3. dig_H hints
FAIL_H4 = "  FAIL test_calibration_words:90: dig_H4: got 5 want -300 (0xE4[7:0]<<4 | 0xE5[3:0])\n"


def test_dig_h_snippet_when_calibration_fails_on_h4_h5_h6():
    out = _dig_h_hints(FAIL_H4, "bme280")
    assert "(int16_t)(int8_t)E4 << 4" in out.replace("((", "(") or "(int8_t)E4" in out
    assert "dig_H5" in out and "dig_H6 = (int8_t)E7" in out and "E5 & 0x0F" in out and "E5 >> 4" in out
    assert _dig_h_hints("  FAIL test_calibration_words:87: dig_H1: got 1 want 2\n", "bme280") == ""
    assert _dig_h_hints(FAIL_H4, "sx1272") == ""


# 4. write order
BAD = """int bme280_set_config(bme280_dev_t *dev, uint8_t t, uint8_t p, uint8_t h, uint8_t m) {
    wr(dev->addr, 0xF4, (t << 5) | (p << 2) | m);
    wr(dev->addr, 0xF2, h);
    return BME280_OK;
}
"""
GOOD = """int bme280_set_config(bme280_dev_t *dev, uint8_t t, uint8_t p, uint8_t h, uint8_t m) {
    int rc = wr(dev->addr, 0xF2, h); if (rc) return rc;
    return wr(dev->addr, 0xF4, (t << 5) | (p << 2) | m);
}
"""


def test_write_order_flags_ctrl_meas_before_ctrl_hum_and_ignored_errors():
    hint = _write_order_hints(BAD, "bme280")
    assert "BEFORE ctrl_hum" in hint and "BME280_E_BUS" in hint
    assert _write_order_hints(GOOD, "bme280") == ""
    assert _write_order_hints(BAD, "sx1272") == ""


def test_write_order_resolves_register_names():
    code = ("#define R_MEAS 0xF4\n#define R_HUM 0xF2\n"
            + BAD.replace("0xF4", "R_MEAS").replace("0xF2", "R_HUM"))
    assert "BEFORE ctrl_hum" in _write_order_hints(code, "bme280")


def test_reference_drivers_pass_the_static_check():
    ref = REF / "bme280.c"
    if ref.exists():
        assert _write_order_hints(ref.read_text(), "bme280") == ""


# best attempt
def test_failed_run_ends_on_the_best_attempt(tmp_path):
    res = RunResult("sx1272", "m", False, 5, 9, 0.0, "RESULT 3/14 tests passed", str(tmp_path))
    best = ((13, 89), 3, '#include "sx1272.h"\nint x;\n', "RESULT 13/14 tests passed (89/90 checks)\n")
    (tmp_path / "sx1272.c").write_text("worse")
    _keep_best(tmp_path, "sx1272", res, best)
    assert "int x;" in (tmp_path / "sx1272.c").read_text()
    assert res.best_attempt == 3 and "13/14" in res.best_tests
    assert json.loads(json.dumps(res.__dict__))["best_attempt"] == 3


def test_successful_run_keeps_its_file(tmp_path):
    res = RunResult("sx1272", "m", True, 4, 6, 0.0, "RESULT 14/14 tests passed", str(tmp_path))
    (tmp_path / "sx1272.c").write_text("final")
    _keep_best(tmp_path, "sx1272", res, ((14, 90), 4, "other", "RESULT 14/14"))
    assert (tmp_path / "sx1272.c").read_text() == "final" and res.best_attempt == 4
