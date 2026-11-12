FPE_OUT = """[PASS] init_ok_and_chip_id
[FAIL] soft_reset
/w/run/bme280.c:3:18: runtime error: division by zero
AddressSanitizer:DEADLYSIGNAL
=================================================================
==1==ERROR: AddressSanitizer: FPE on unknown address 0x5e5 (pc 0x5e5 bp 0x7 sp 0x7 T0)
    #0 0x5e5 in compensate_P /w/run/bme280.c:3
    #1 0x5e6 in bme280_read /w/run/bme280.c:9
    #2 0x5e7 in check_measurement /x/tests/bme280/test_bme280.c:148
SUMMARY: AddressSanitizer: FPE /w/run/bme280.c:3 in compensate_P
==1==ABORTING"""

CODE = "int f(void) {\n  int64_t p = 0;\n  p = (p - 2048) / ((int64_t)c.dig_P1 >> 17);\n}\n"


def test_fpe_crash_is_explained_as_division_by_zero_with_divisor():
    from regpilot.agent import _crash_report
    out = _crash_report(FPE_OUT, "bme280", CODE)
    assert out.startswith("[CRASH] check_measurement: AddressSanitizer FPE")
    assert "division" in out and "invalid pointer" not in out
    assert "`((int64_t)c.dig_P1 >> 17)`" in out and "shifts right by 17" in out
    assert "[FAIL] soft_reset" in out


def test_fpe_without_code_still_generic():
    from regpilot.agent import _crash_report
    out = _crash_report(FPE_OUT, "bme280")
    assert "by ZERO" in out and "invalid pointer" not in out
