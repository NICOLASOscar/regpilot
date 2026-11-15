from regpilot.agent import _stall_hints, _struct_members

HEADER = """
typedef struct {
    uint8_t addr;      /* I2C address */
    int32_t t_fine;    // internal
    uint8_t buf[4];
    uint8_t *data;
} foo_dev_t;
"""


def test_struct_members_parsed_from_header():
    assert _struct_members(HEADER, "foo_dev_t") == ["addr", "t_fine", "buf", "data"]
    assert _struct_members(HEADER, "bar_t") == []


def test_unknown_member_lists_real_fields_from_spec():
    err = "x.c:71:22: error: ‘sx1272_dev_t’ has no member named ‘addr’\n"
    hints = _stall_hints(err, "sx1272")
    assert "sx1272_dev_t has NO member addr" in hints
    assert "frequency" in hints and "op_mode" in hints   # real fields from specs/sx1272.h
    assert "wr(reg, v)" in hints                           # SPI: no device address


def test_value_passed_as_hal_buffer_points_to_helpers():
    err = ("x.c:74:25: error: passing argument 2 of ‘hal_spi_write’ makes pointer from "
           "integer without a cast [-Wint-conversion]\n")
    hints = _stall_hints(err, "sx1272")
    assert "POINTER" in hints and "static int wr(uint8_t reg, uint8_t v)" in hints


def test_no_hint_for_clean_output():
    assert _stall_hints("RESULT 10/10 passed", "sx1272") == ""


PREV = """#include "foo.h"
#define REG_A 0x01
#define REG_B 0x02 // p. 3
static int helper(uint8_t v) { return wr(REG_A, v); }
int foo_init(foo_dev_t *dev) {
    if (!dev) { return -1; }   /* } in comment */
    const char *s = "}";
    return helper(s[0]);
}
int foo_read(foo_dev_t *dev) { return 0; }
"""


def test_func_defs_brace_matched():
    from regpilot.agent import _func_defs
    defs = _func_defs(PREV)
    assert list(defs) == ["helper", "foo_init", "foo_read"]
    assert defs["foo_init"].endswith("return helper(s[0]);\n}")


def test_restore_dropped_functions_with_their_deps():
    from regpilot.agent import _func_defs, _restore_missing
    new = '#include "foo.h"\nint foo_read(foo_dev_t *dev) { return 1; }\n'
    code, restored = _restore_missing(new, PREV, ["foo_init", "foo_read"])
    assert restored == ["foo_init"]
    defs = _func_defs(code)
    assert defs["foo_read"] == "int foo_read(foo_dev_t *dev) { return 1; }"   # new one kept
    assert "helper" in defs and "#define REG_A 0x01" in code and "REG_B" not in code
    assert "wr(" in code and "static int wr" not in code
    assert _restore_missing(PREV, PREV, ["foo_init", "foo_read"]) == (PREV, [])



def test_restore_puts_helpers_the_new_function_uses_before_it():
    from regpilot.agent import _func_defs, _restore_missing
    new = '#include "foo.h"\nint foo_read(foo_dev_t *dev) { return helper(REG_B); }\n'
    code, restored = _restore_missing(new, PREV, ["foo_init", "foo_read"])
    assert restored == ["foo_init"]
    assert code.index("#define REG_B") < code.index("int foo_read")
    assert code.index("static int helper") < code.index("int foo_read")
    assert code.count("static int helper") == 1 and "foo_init" in _func_defs(code)


def test_submission_sig_ignores_function_order():
    from regpilot.agent import _restore_missing, _resends, _submission_sig
    prev = ('#include "foo.h"\n#define REG_A 0x01\n'
            "int foo_init(foo_dev_t *dev) { return wr(REG_A, 1); }\n"
            "int foo_read(foo_dev_t *dev) { return 0; }\n")
    one = '#include "foo.h"\nint foo_read(foo_dev_t *dev) { return 0; }\n'
    code, _ = _restore_missing(one, prev, ["foo_init", "foo_read"])
    assert _submission_sig(code) == _submission_sig(prev)
    assert _resends(_submission_sig(one), _submission_sig(prev))
    changed = one.replace("return 0", "return 1")
    assert _submission_sig(_restore_missing(changed, prev, ["foo_init", "foo_read"])[0]) \
        != _submission_sig(prev)
    assert not _resends(_submission_sig(changed), _submission_sig(prev))


def test_focus_request_names_first_failing_function():
    from regpilot.agent import _focus_request
    out = ("[PASS] init_ok\n  FAIL test_set_config_order:108: ctrl_b must be written first\n"
           "[FAIL] set_config_order\n[FAIL] read_values\nRESULT 1/3 tests passed\n")
    contract = {"init": "Init.", "set_config": "Write B then A.", "read": "Read."}
    msg = _focus_request(out, contract, "foo")
    assert "ONLY the corrected definition of foo_set_config()" in msg
    assert "Write B then A." in msg and "ctrl_b must be written first" in msg
    assert _focus_request("[PASS] init_ok\n", contract, "foo") == ""

PROTOS = {
    "foo_set": "int foo_set(foo_dev_t *dev, uint8_t mode);",
    "foo_tx": "int foo_tx(foo_dev_t *dev, const uint8_t *data, uint8_t len);",
    "foo_irq": "uint8_t foo_irq(foo_dev_t *dev);",
}


def test_fix_signatures_retypes_same_shape_keeps_names():
    from regpilot.agent import _fix_signatures
    code = ("foo_status_t foo_set(foo_dev_t* d, int m) {\n    return foo_tx(d, 0, m);\n}\n"
            "static int foo_irq(foo_dev_t *dev);\n"
            "int foo_tx(foo_dev_t *dev, uint8_t *buf,\n           int n) { return 0; }\n")
    out, fixed = _fix_signatures(code, PROTOS)
    assert fixed == ["foo_irq", "foo_set", "foo_tx"]
    assert "int foo_set(foo_dev_t *d, uint8_t m) {\n    return foo_tx(d, 0, m);" in out
    assert "uint8_t foo_irq(foo_dev_t *dev);" in out
    assert "int foo_tx(foo_dev_t *dev, const uint8_t *buf, uint8_t n) {" in out


def test_fix_signatures_leaves_real_shape_differences_to_the_model():
    from regpilot.agent import _fix_signatures
    code = ("void foo_irq(foo_dev_t *dev) { }\n"          # void vs value return
            "int foo_set(foo_dev_t *dev) { return 0; }\n"  # missing parameter
            "int foo_tx(foo_dev_t *dev, uint8_t d, uint8_t len) { return 0; }\n"  # value vs pointer
            "int foo_set(foo_dev_t *dev, uint8_t mode);\n")  # already exact
    assert _fix_signatures(code, PROTOS) == (code, [])


ASAN_DUMP = """  FAIL test_tx_packet:231: payload must be written to RegFifo
[FAIL] tx_packet
AddressSanitizer:DEADLYSIGNAL
=================================================================
==1==ERROR: AddressSanitizer: SEGV on unknown address 0x000000000055 (pc 0x7 bp 0x7 sp 0x7 T0)
==1==The signal is caused by a READ memory access.
    #0 0x736e857a73de  (/usr/lib/x86_64-linux-gnu/libc.so.6+0x1a73de) (BuildId: 06)
    #2 0x736e862ed834 in memcmp ../../src/libsanitizer/sanitizer_common_interceptors.inc:880
    #4 0x574d4c71ea87 in test_rx_packet_success /x/tests/sx1272/test_sx1272.c:261
    #5 0x574d4c720588 in main /x/tests/sx1272/test_sx1272.c:354
rax = 0x000000000000001f  rbx = 0x0000000000000005
SUMMARY: AddressSanitizer: SEGV (/usr/lib/x86_64-linux-gnu/libc.so.6+0x1a73de)
==1==ABORTING"""


def test_asan_dump_condensed_to_crashing_test_and_kept_test_lines():
    from regpilot.agent import _crash_report, _failing_contract, _result_line
    out = _crash_report(ASAN_DUMP, "sx1272")
    assert out.startswith("[CRASH] rx_packet_success: AddressSanitizer SEGV, READ of address 0x000000000055")
    assert "test_sx1272.c:261" in out and "caller-provided pointer" in out
    assert "[FAIL] tx_packet" in out and "payload must be written" in out   # lines before the crash kept
    assert "rax =" not in out and "BuildId" not in out                       # dump noise dropped
    assert _result_line(out) == "[CRASH] rx_packet_success: AddressSanitizer SEGV"
    assert "- sx1272_rx:" in _failing_contract(out, {"rx": "receive", "tx": "send"}, "sx1272")


def test_asan_crash_in_driver_names_driver_line():
    from regpilot.agent import _crash_report
    dump = ASAN_DUMP.replace("#2 0x736e862ed834 in memcmp ../../src/libsanitizer/sanitizer_common_interceptors.inc:880",
                             "#2 0x736e862ed834 in sx1272_rx /w/run/sx1272.c:97")
    out = _crash_report(dump, "sx1272")
    assert "Your driver crashed in sx1272_rx() at sx1272.c:97" in out


def test_output_without_asan_unchanged():
    from regpilot.agent import _crash_report
    txt = "x.c:3:5: runtime error: signed integer overflow\nRESULT 1/2 tests passed (3/4 checks)"
    assert _crash_report(txt, "sx1272") == txt


def test_undeclared_constants_mapped_to_header_defines():
    from regpilot.agent import _header_names_for
    header = ("#ifndef FOO_H\n#define FOO_H\n#define FOO_OK 0\n#define FOO_REG_MODEM_CONFIG3 0x26\n"
              "#define FOO_REG_IRQ_FLAGS 0x12\n#define FOO_REG_LNA 0x0C\n#define FOO_LNA_GAIN_MASK 0xE0\n")
    out = _header_names_for(["REG_MODEM_CONFIG_3", "FOO_REG_IRQ_FLAGS1", "REG_LNA_GAIN", "REG_XYZ"], header)
    assert out == ["  REG_MODEM_CONFIG_3 -> FOO_REG_MODEM_CONFIG3",
                   "  FOO_REG_IRQ_FLAGS1 -> FOO_REG_IRQ_FLAGS",
                   "  REG_LNA_GAIN -> not in the header; closest names: FOO_REG_LNA, FOO_LNA_GAIN_MASK"]
    assert _header_names_for(["REG_A"], "") == []


def test_undeclared_hint_uses_spec_header():
    err = "x.c:126:12: error: ‘REG_MODEM_CONFIG_3’ undeclared (first use in this function)\n"
    assert "REG_MODEM_CONFIG_3 -> SX1272_REG_MODEM_CONFIG3" in _stall_hints(err, "sx1272")


HANGING = """#include "sx1272.h"
#define REG_IRQ_FLAGS1 0x3E
int sx1272_rx(sx1272_dev_t *dev, sx1272_rx_t *rx) {
    uint8_t irq;
    while (1) {
        if (rd(REG_IRQ_FLAGS1, &irq) != 0) return -1;
        if (irq & 0x40) break;
    }
    return 0;
}
"""


def test_timeout_names_hung_test_loop_and_header_register():
    from regpilot.agent import _contract, _failing_contract, _result_line, _timeout_report, ROOT
    partial = "[PASS] init_ok_and_chip_id\n[PASS] init_bus_error_and_params\n"
    out = _timeout_report(partial, HANGING, "sx1272")
    assert _result_line(out) == "[HANG] soft_reset: TESTS TIMED OUT after 10 s"
    assert "sx1272_rx() at sx1272.c:5: while (1)" in out
    assert "REG_IRQ_FLAGS1 -> SX1272_REG_IRQ_FLAGS" in out
    assert out.rstrip().endswith("[PASS] init_bus_error_and_params")
    contract = _contract((ROOT / "specs/sx1272.h").read_text(), "sx1272")
    assert "- sx1272_soft_reset:" in _failing_contract(out, contract, "sx1272")


def test_timeout_without_loops_or_output_stays_generic():
    from regpilot.agent import _timeout_report
    out = _timeout_report("", "int sx1272_init(sx1272_dev_t *d) { return 0; }\n", "sx1272")
    assert out.startswith("[HANG] init_ok_and_chip_id:")
    assert "Unbounded loops" not in out and "before the hang" not in out


def test_implicit_function_mapped_to_real_api():
    err = ("x.c:61:5: error: implicit declaration of function ‘sx1272_delay_ms’ [-Wimplicit-function-declaration]\n"
           "x.c:141:31: error: implicit declaration of function ‘malloc’ [-Wimplicit-function-declaration]\n"
           "x.c:9:5: error: implicit declaration of function ‘memcpy’ [-Wimplicit-function-declaration]\n"
           "x.c:12:5: error: implicit declaration of function ‘my_helper’ [-Wimplicit-function-declaration]\n"
           "x.c:13:5: error: implicit declaration of function ‘hal_i2c_write’ [-Wimplicit-function-declaration]\n")
    hints = _stall_hints(err, "sx1272")
    assert "sx1272_delay_ms does not exist: call hal_delay_ms instead: void hal_delay_ms(uint32_t ms);" in hints
    assert "malloc: no heap" in hints
    assert "memcpy: add #include <string.h>" in hints
    assert "my_helper is not in the header or hal.h" in hints
    assert "hal_i2c_write: this part is on SPI" in hints


def test_sure_renames_keep_kind_and_index():
    from regpilot.agent import _sure_renames
    header = ("#define FOO_REG_VERSION 0x42\n#define FOO_REG_FR_MSB 0x06\n#define FOO_REG_IRQ_FLAGS 0x12\n"
              "#define FOO_REG_AGC_THRESH5 0x66\n#define FOO_IRQ_RX_TIMEOUT 0x80\n")
    out = _sure_renames(["REG_VERSION", "FOO_REG_FRF_MSB", "FOO_REG_IRQ_FLAGS1",
                         "REG_AGC_THRESH6", "FOO_RX_TIMEOUT", "version"], header)
    assert out == {"REG_VERSION": "FOO_REG_VERSION", "FOO_REG_FRF_MSB": "FOO_REG_FR_MSB",
                   "FOO_REG_IRQ_FLAGS1": "FOO_REG_IRQ_FLAGS"}


def test_candidates_ranked_by_shared_words():
    from regpilot.agent import _header_names_for
    header = ("#define FOO_MODE_SLEEP 0\n#define FOO_MODE_STANDBY 1\n#define FOO_MODE_TX 3\n"
              "#define FOO_MODE_RX 5\n#define FOO_OP_MODE_LONG_RANGE_MODE 0x80\n")
    out = _header_names_for(["FOO_LONG_RANGE_MODE", "FOO_SLEEP_MODE"], header)
    assert out[0].startswith("  FOO_LONG_RANGE_MODE -> not in the header; closest names: FOO_OP_MODE_LONG_RANGE_MODE,")
    assert out[1].startswith("  FOO_SLEEP_MODE -> not in the header; closest names: FOO_MODE_SLEEP,")


def test_harness_respells_sure_header_names(tmp_path):
    from regpilot.agent import Harness
    code = ('#include "sx1272.h"\n'
            "int sx1272_read_version(uint8_t *v) { return hal_spi_read(REG_VERSION, v, 1); }\n")
    h = Harness("sx1272", tmp_path)
    ok, out = h.check(code, 1)
    assert not ok and h.renames == {"REG_VERSION": "SX1272_REG_VERSION"}
    assert "REG_VERSION -> SX1272_REG_VERSION" in out and "undeclared" not in out
    assert "hal_spi_read(SX1272_REG_VERSION" in (tmp_path / "sx1272.attempt1.c").read_text()


def test_unknown_consts_guard():
    from regpilot import agent
    hdr = "#define SX1272_REG_RSSI_VALUE 0x1B\n#define SX1272_OK 0\n"
    code = "#define MY_X 1\nint f(){ return SX1272_REG_RSSI + SX1272_REG_RSSI_VALUE + MY_X + SX1272_OK; } // FOO_BAR\n"
    assert agent._unknown_consts(code, hdr) == ["SX1272_REG_RSSI"]


def test_invented_error_code_gets_header_return_codes():
    # SX1272_E_TIMEOUT used to get "closest names: SX1272_IRQ_RX_TIMEOUT, ..." (registers)
    from regpilot.agent import _header_names_for
    header = ("#define FOO_OK 0\n#define FOO_E_BUS -1  /* a HAL call failed */\n"
              "#define FOO_E_PARAM -3\n#define FOO_IRQ_RX_TIMEOUT 0x80\n#define FOO_MODE_SLEEP 0\n")
    out = _header_names_for(["FOO_E_TIMEOUT", "FOO_E_PARM", "FOO_RX_TIMEOUT"], header)
    assert out[0] == ("  FOO_E_TIMEOUT -> not in the header, and you may not add error codes. The ONLY "
                      "return codes are: FOO_OK, FOO_E_BUS (a HAL call failed), FOO_E_PARAM. "
                      "Return one of these.")
    assert out[1] == "  FOO_E_PARM -> FOO_E_PARAM"
    assert out[2] == "  FOO_RX_TIMEOUT -> FOO_IRQ_RX_TIMEOUT"   # not an error name: unchanged


def test_undeclared_error_code_hint_uses_spec_header():
    err = "x.c:59:36: error: ‘SX1272_E_TIMEOUT’ undeclared (first use in this function)\n"
    hints = _stall_hints(err, "sx1272")
    assert "SX1272_E_TIMEOUT -> not in the header, and you may not add error codes" in hints
    assert "SX1272_E_BUS (a HAL call failed)" in hints and "SX1272_IRQ_RX_TIMEOUT" not in hints


def test_struct_members_comma_declarators():
    from regpilot.agent import _struct_members
    h = "typedef struct { uint16_t a; int16_t b, c; uint8_t d[4]; int8_t e:4, f; } t_t;"
    assert _struct_members(h, "t_t") == ["a", "b", "c", "d", "e", "f"]


def test_think_disabled_only_for_hybrid_qwen3():
    from regpilot.agent import _think_kw
    assert _think_kw("qwen3:8b") == {"think": False}
    assert _think_kw("qwen3:14b") == {"think": False}
    assert _think_kw("qwen3:4b-instruct-2507-q4_K_M") == {}
    assert _think_kw("llama3.2:3b") == {}


def test_bounds_hint_quotes_line_and_size():
    from regpilot.agent import _bounds_hints
    code = "int f(void) {\n  uint8_t b[24];\n  x = b[24];\n}\n"
    out = ("/w/bme280.c:3:7: runtime error: index 24 out of bounds for type 'uint8_t [24]'\n"
           "/w/bme280.c:3:7: runtime error: index 24 out of bounds for type 'uint8_t [24]'\n")
    h = _bounds_hints(out, code)
    assert "Line 3: `x = b[24];`" in h and "0..23" in h and h.count("Line 3") == 1
    assert _bounds_hints("RESULT 8/8", code) == ""


def test_byteswap_hint_detects_swapped_words_only():
    from regpilot.agent import _byteswap_hints
    out = ("  FAIL test_calibration_words:81: dig_T: got 17775 28520 6396, want 28485 26735 -1000\n"
           "  FAIL test_calibration_words:83: dig_P1..P9 mismatch (P2 got 30166 want -10635, P8 got 2777 want -10230)\n")
    h = _byteswap_hints(out)
    assert "got 17775 (0x456F) want 28485 (0x6F45)" in h and "got 6396" in h and "got 30166" in h
    assert "got 2777" not in h
    assert _byteswap_hints("  FAIL x:1: dig_H1: got 0 want 75\n  FAIL y:2: temperature 1555, want 2039\n") == ""


def test_byteswap_hint_quotes_wrong_combine_lines_with_fix():
    from regpilot.agent import _byteswap_hints
    out = "  FAIL test_calibration_words:81: dig_T: got 17775 28520, want 28485 26735\n"
    code = ("  t1 = (buf[0] << 8) | buf[1];\n"
            "  p2 = (int16_t)(buf[8] << 8) | buf[9];\n"
            "  h4 = (buf[26] << 4) | (buf[27] & 0x0F);\n"   # not a <<8 swap: must not be quoted
            "  var1 = (int32_t)raw_temp_msb << 12;\n")      # not a two-byte combine: not quoted
    h = _byteswap_hints(out, code)
    assert "`t1 = (buf[0] << 8) | buf[1]`" in h and "`t1 = buf[0] | (buf[1] << 8)`" in h
    assert "`p2 = (int16_t)(buf[8] << 8) | buf[9]`" in h
    assert "`p2 = (int16_t)(buf[8] | (buf[9] << 8))`" in h
    assert "h4" not in h and "var1" not in h
    assert "buf[i] | (buf[i+1] << 8)" in h
    # no code given: prose-only hint, still fires
    assert "BYTE ORDER" in _byteswap_hints(out)


def test_member_hints_nested_struct_and_parameters():
    from regpilot.agent import _member_hints
    out = ("x.c:26:8: error: ‘bme280_dev_t’ has no member named ‘dig_T1’\n"
           "   26 |     dev->dig_T1 = 0;\n"
           "x.c:74:9: error: ‘bme280_dev_t’ has no member named ‘osrs_t’\n")
    (h,) = _member_hints(out, "bme280")
    assert "`dev->calib.dig_T1`" in h
    assert "osrs_t are function PARAMETERS" in h
    assert "dig_T1 are function" not in h


OVERRUN_DUMP = """[PASS] nothing_yet
=================================================================
==1==ERROR: AddressSanitizer: stack-buffer-overflow on address 0x7bb6a33f00da at pc 0x1 bp 0x2 sp 0x3
WRITE of size 7 at 0x7bb6a33f00da thread T0
    #0 0x1 in memcpy ../../src/libsanitizer/sanitizer_common_interceptors.inc:827
    #1 0x2 in hal_i2c_read /x/hal/mock/hal_mock.c:60
    #2 0x3 in foo_init /w/run/foo.c:5
    #3 0x4 in test_init_ok /x/tests/foo/test_foo.c:40
SUMMARY: AddressSanitizer: stack-buffer-overflow
==1==ABORTING"""
OVERRUN_CODE = ("int foo_init(foo_dev_t *dev) {\n"
                "    uint8_t buf[26];\n"
                "    uint8_t small[2];\n"
                "    if (hal_i2c_read(dev->addr, 0x10, buf, 26) != 0) return -1;\n"
                "    if (hal_i2c_read(dev->addr, 0x40, &buf[24], 7) != 0) return -1;\n"
                "    return 0;\n}\n")


def test_crash_report_quotes_the_line_and_sizes_the_overrun():
    from regpilot.agent import _crash_report
    out = _crash_report(OVERRUN_DUMP, "foo", OVERRUN_CODE)
    assert "Your driver crashed in foo_init() at foo.c:5" in out
    assert "The line is: `if (hal_i2c_read(dev->addr, 0x40, &buf[24], 7) != 0) return -1;`" in out
    assert "7 bytes into buf[24]..buf[30]" in out and "only 26 elements (buf[0]..buf[25])" in out
    assert "[PASS] nothing_yet" in out


def test_overrun_hint_forms_and_silence():
    from regpilot.agent import _overrun_hint
    body = OVERRUN_CODE
    assert "9 bytes into small[0]..small[8]" in _overrun_hint("hal_i2c_read(a, 0x90, small, 9);", body)
    assert "buf[20]..buf[27]" in _overrun_hint("x = hal_spi_read(0x90, buf + 20, 8);", body)
    assert _overrun_hint("hal_i2c_read(a, 0x10, buf, 26);", body) == ""       # fits
    assert _overrun_hint("hal_i2c_read(a, 0x10, buf, sizeof(buf));", body) == ""
    assert _overrun_hint("hal_i2c_read(a, 0x10, out, 9);", body) == ""        # size unknown
    assert _overrun_hint("dev->x = buf[30];", body) == ""                      # not a bus call
    assert _overrun_hint("", "") == ""


def test_grow_arrays_sizes_local_arrays_to_the_code_that_uses_them():
    from regpilot.agent import _grow_arrays
    code, notes = _grow_arrays(OVERRUN_CODE)                 # &buf[24], 7 into buf[26]
    assert "uint8_t buf[31];" in code and "uint8_t small[2];" in code
    assert notes == ["`buf` in foo_init(): 26 -> 31 elements (a bus transfer writes up to buf[30])"]
    assert _grow_arrays(code) == (code, [])                  # nothing left to enlarge

    src = ("int foo_read(foo_dev_t *dev) {\n"
           "    uint8_t raw[6] = {0};\n"
           "    if (hal_spi_read(0x10, raw, 6) != 0) return -1;\n"
           "    dev->x = raw[6] << 8 | raw[0x07];\n"
           "    return 0;\n}\n")
    code, (note,) = _grow_arrays(src)
    assert "uint8_t raw[8] = {0};" in code and "raw[6] << 8 | raw[0x07]" in code
    assert "6 -> 8 elements (the code uses raw[7]" in note
    assert "fill only raw[0]..raw[5], so raw[6]..raw[7] hold garbage" in note


def test_grow_arrays_leaves_ambiguous_arrays_alone():
    from regpilot.agent import MAX_GROWN_ARRAY, _grow_arrays
    for body in ("uint8_t b[4]; hal_i2c_read(a, 0x10, b, sizeof(b)); x = b[5];",   # size is a length
                 "uint8_t b[2][4]; x = b[3][1];",                                # 2-D
                 "if (a) { uint8_t b[2]; x = b[3]; } else { uint8_t b[8]; }",    # declared twice
                 "uint8_t b[4]; x = b[3]; y = dev->b[9]; z = cb[7];",            # other objects
                 f"uint8_t b[4]; x = b[{MAX_GROWN_ARRAY}];",                     # a wrong index
                 "x = table[9];"):                                               # not a local
        src = "static const uint8_t table[4] = {1, 2, 3, 4};\nint foo_f(uint8_t a) {\n    " + body + "\n    return 0;\n}\n"
        assert _grow_arrays(src) == (src, []), body
