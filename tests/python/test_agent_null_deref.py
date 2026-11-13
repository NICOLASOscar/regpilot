NULL_OUT = """[PASS] init_ok_and_chip_id
  FAIL test_set_config_rejects_bad_args:121: mode=2 must be rejected
/w/run/bme280.c:4:18: runtime error: member access within null pointer of type 'struct bme280_dev_t'
AddressSanitizer:DEADLYSIGNAL
=================================================================
==1==ERROR: AddressSanitizer: SEGV on unknown address 0x000000000000 (pc 0x5e5 bp 0x7 sp 0x7 T0)
==1==The signal is caused by a READ memory access.
    #0 0x5e5 in bme280_set_config /w/run/bme280.c:4
    #1 0x5e7 in test_set_config_rejects_bad_args /x/tests/bme280/test_bme280.c:121
SUMMARY: AddressSanitizer: SEGV /w/run/bme280.c:4 in bme280_set_config
==1==ABORTING"""

CODE = ("int bme280_set_config(bme280_dev_t *dev, uint8_t osrs_t, uint8_t mode) {\n"
        "    if (mode > 3) return -3;\n"
        "    uint8_t c = mode;\n"
        "    return wr(dev->i2c_addr, 0xF4, c);\n}\n")


def test_null_deref_names_pointer_params_and_header_error_code():
    from regpilot.agent import _crash_report
    out = _crash_report(NULL_OUT, "bme280", CODE)
    assert out.startswith("[CRASH] set_config_rejects_bad_args: AddressSanitizer SEGV")
    assert "NULL pointer" in out and "past the end of a buffer" not in out
    assert "if (dev == NULL) return BME280_E_PARAM;" in out
    assert "mode=2 must be rejected" in out


def test_non_null_segv_keeps_generic_text():
    from regpilot.agent import _crash_report
    dump = NULL_OUT.replace("0x000000000000", "0x7ffd12345678").replace(
        "member access within null pointer", "load of misaligned address")
    out = _crash_report(dump, "bme280", CODE)
    assert "past the end of a buffer" in out and "NULL pointer" not in out


def test_null_deref_shows_own_opening_lines_with_guard_inserted():
    from regpilot.agent import _crash_report
    out = _crash_report(NULL_OUT, "bme280", CODE)
    sig = "int bme280_set_config(bme280_dev_t *dev, uint8_t osrs_t, uint8_t mode) {"
    assert "Your first statement never tests dev" in out
    assert f"now begins:\n  {sig}\n      if (mode > 3) return -3;\n" in out
    assert (f"Change it to:\n  {sig}\n      if (dev == NULL) return BME280_E_PARAM;\n"
            "      if (mode > 3) return -3;\n") in out
