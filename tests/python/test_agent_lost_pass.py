from regpilot.agent import _lost_pass_hints, _record_passes

CONTRACT = {"read_rssi": "Read current RSSI.", "set_power": "Set power."}

GOOD = """int8_t dev_read_rssi(dev_t *d) {
    uint8_t v; rd(DEV_REG_A, &v); return -100 + v;
}
int dev_set_power(dev_t *d) { return wr(DEV_REG_P, 1); }
"""
BROKEN = """int8_t dev_read_rssi(dev_t *d) {
    uint8_t v; rd(DEV_REG_B, &v); return v;
}
int dev_set_power(dev_t *d) { return wr(DEV_REG_P, 2); }
"""
OUT_GOOD = "[PASS] read_rssi_snr\n  FAIL test_set_power:9: bad\n[FAIL] set_power\nRESULT 1/2 tests passed (3/4 checks)\n"
OUT_BROKEN = "  FAIL test_read_rssi_snr:3: rssi = 0\n[FAIL] read_rssi_snr\n[PASS] set_power\nRESULT 1/2 tests passed (3/4 checks)\n"


def test_shows_own_passing_version_of_a_broken_function():
    passed = {}
    _record_passes(OUT_GOOD, GOOD, 5, CONTRACT, "dev", passed)
    _record_passes(OUT_BROKEN, BROKEN, 7, CONTRACT, "dev", passed)
    h = _lost_pass_hints(OUT_BROKEN, BROKEN, passed)
    assert "read_rssi_snr PASSED in your attempt 5" in h
    assert "rd(DEV_REG_A, &v)" in h and "DEV_REG_B" not in h
    assert "set_power" not in h


def test_silent_when_function_unchanged_or_never_passed():
    passed = {}
    _record_passes(OUT_GOOD, GOOD, 5, CONTRACT, "dev", passed)
    assert _lost_pass_hints(OUT_BROKEN, GOOD.replace("-100 + v;", "-100 + v; /* x */"), passed) == ""
    assert _lost_pass_hints(OUT_GOOD, GOOD, {}) == ""


def test_unfinished_run_records_nothing():
    passed = {}
    _record_passes("[PASS] read_rssi_snr\n[HANG] set_power: TIMED OUT\n", GOOD, 1, CONTRACT, "dev", passed)
    assert passed == {}
