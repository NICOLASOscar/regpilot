from pathlib import Path

from regpilot.agent import _formula_hints, _register_coverage_hints, _register_reads
from regpilot.config import load_config

ROOT = Path(__file__).resolve().parents[2]

CODE = """
static int rd(uint8_t addr, uint8_t reg, uint8_t *v) { return hal_i2c_read(addr, reg, v, 1); }
int init(void) {
    uint8_t calib[25]; uint8_t h[8]; uint8_t x;
    hal_i2c_read(0x76, 0x88, calib, sizeof(calib));
    hal_i2c_read(0x76, 0xE1, h, 8);
    rd(0x76, 0xD0, &x);
    return 0;
}
int meas(void) { uint8_t d[8]; return hal_i2c_read(0x76, 0xFA, d, 8); }
"""
OUT = """FAIL test_calibration_words:87: dig_H1: got 0 want 75 (register 0xA1)
FAIL test_set_config_registers_and_order:105: ctrl_hum (0xF2) = 0x04, want osrs_h=1
FAIL test_read:140: data must be read from 0xF7..0xFE in ONE burst
FAIL test_read:150: temperature = 1846, want 2039
RESULT 4/8 tests passed (25/43 checks)
"""


def test_register_reads_resolve_sizeof_and_wrappers():
    assert _register_reads(CODE) == [(0x88, 25), (0xD0, 1), (0xE1, 8), (0xFA, 8)]


def test_coverage_flags_unread_register_and_misaligned_burst_only():
    h = _register_coverage_hints(OUT, CODE)
    assert "Register 0xA1" in h
    assert "0xF7..0xFE in ONE read call: start at 0xF7 with length 8" in h
    assert "0xF2" not in h.split("\n", 1)[1] and "0x04" not in h  # written reg / value, not reads
    fixed = CODE.replace("0x88, calib, sizeof(calib)", "0x88, calib, 26").replace("0xFA, d", "0xF7, d")
    assert _register_coverage_hints(OUT, fixed) == ""


def test_formula_hint_quotes_compensation_page_ascii():
    cfg = load_config(ROOT / "config.example.yaml")
    main = Path.home() / "regpilot" / "data"  # autoloop worktree shares the main checkout's data
    if not (cfg.path("data_dir") / "pages" / "bme280.json").exists() and (main / "pages" / "bme280.json").exists():
        cfg.data_dir = str(main)
    if not (cfg.path("data_dir") / "pages" / "bme280.json").exists():
        import pytest
        pytest.skip("datasheet pages not extracted")
    h = _formula_hints(OUT, "bme280", cfg)  # no header: verbatim page
    hc = _formula_hints(OUT, "bme280", cfg, (ROOT / "specs" / "bme280.h").read_text())
    assert "4.2.3 Compensation formulas" in hc and "dev->t_fine = var1 + var2;" in hc and "BME280_S32_t" not in hc
    assert "4.2.3 Compensation formulas" in h
    assert "dig_T1<<1" in h.replace(" ", "") and "419430400" in h  # humidity tail from next page
    assert "\u2013" not in h
    assert _formula_hints("FAIL test_x:1: ctrl_hum (0xF2) = 0x04, want 1\n", "bme280", cfg) == ""


def test_formula_hint_on_crash_inside_conversion_helper():
    # rtx3060 bme280 run: a div-by-zero in compensate_P() aborted the tests before any value
    # was compared, so no FAIL line named a quantity and the formulas were never quoted.
    cfg = load_config(ROOT / "config.example.yaml")
    main = Path.home() / "regpilot" / "data"
    if not (cfg.path("data_dir") / "pages" / "bme280.json").exists() and (main / "pages" / "bme280.json").exists():
        cfg.data_dir = str(main)
    if not (cfg.path("data_dir") / "pages" / "bme280.json").exists():
        import pytest
        pytest.skip("datasheet pages not extracted")
    crash = ("[CRASH] check_measurement: AddressSanitizer FPE -- the test program aborted here.\n"
             "Your driver crashed in compensate_P() at bme280.c:26: an integer division (/ or %) by ZERO\n")
    assert "4.2.3 Compensation formulas" in _formula_hints(crash, "bme280", cfg)
    other = crash.replace("compensate_P", "bme280_init")
    assert _formula_hints(other, "bme280", cfg) == ""
