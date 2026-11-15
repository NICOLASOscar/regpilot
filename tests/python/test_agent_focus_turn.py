"""One-function fix turns: used when the feedback does not fit beside a whole-file answer."""
from regpilot.agent import (FIT_OMIT, _cap_bullets, _focus_feedback, _focus_request,
                            _focus_view)

CONTRACT = {"init": "Check the id, read the calibration.", "set_config": "Program it.",
            "read": "Read and compensate."}
OUT = """[PASS] init_ok_and_chip_id
  FAIL test_calibration_words:81: word A: got 1 want 2
  FAIL test_calibration_words:83: word B: got 3 want 4
[FAIL] calibration_words
  FAIL test_set_config_order:108: X must be written BEFORE Y
[FAIL] set_config_order
  FAIL check_measurement:148: value 5, want 6
[FAIL] read_compensation
RESULT 1/4 tests passed (3/7 checks)
bme.c:119:10: runtime error: signed integer overflow"""


def test_view_keeps_only_the_first_failing_functions_checks():
    # calibration_words is named after no function: it goes with the test run before it
    fn, view = _focus_view(OUT, CONTRACT)
    assert fn == "init"
    assert "word A" in view and "word B" in view
    assert "BEFORE" not in view and "value 5" not in view and "runtime error" not in view
    for status in ("[PASS] init_ok_and_chip_id", "[FAIL] calibration_words",
                   "[FAIL] set_config_order", "[FAIL] read_compensation", "RESULT 1/4"):
        assert status in view


def test_view_moves_on_once_the_first_function_passes():
    out = OUT.replace("  FAIL test_calibration_words:81: word A: got 1 want 2\n", "") \
             .replace("  FAIL test_calibration_words:83: word B: got 3 want 4\n", "") \
             .replace("[FAIL] calibration_words", "[PASS] calibration_words")
    fn, view = _focus_view(out, CONTRACT)
    assert fn == "set_config" and "BEFORE" in view and "value 5" not in view


def test_view_rotates_to_the_failing_function_asked_least_often():
    # mac bme280-20261115-015930: 7 one-function turns, all on init; set_config and read
    # never got one
    assert _focus_view(OUT, CONTRACT, {})[0] == "init"
    fn, view = _focus_view(OUT, CONTRACT, {"init": 1})
    assert fn == "set_config" and "BEFORE" in view and "word A" not in view
    fn, view = _focus_view(OUT, CONTRACT, {"init": 1, "set_config": 1})
    assert fn == "read" and "value 5" in view and "BEFORE" not in view
    assert _focus_view(OUT, CONTRACT, {"init": 1, "set_config": 1, "read": 1})[0] == "init"
    # a function whose tests pass is never picked, whatever its count
    fixed = OUT.replace("  FAIL test_set_config_order:108: X must be written BEFORE Y\n", "") \
               .replace("[FAIL] set_config_order", "[PASS] set_config_order")
    assert _focus_view(fixed, CONTRACT, {"init": 2, "read": 1})[0] == "read"
    assert _focus_view(fixed, CONTRACT, {"init": 2, "read": 2})[0] == "init"


def test_view_of_unfinished_runs():
    crash = "[CRASH] read_compensation: AddressSanitizer\nYour driver crashed in x() at x.c:3"
    assert _focus_view(crash, CONTRACT) == ("read", crash)
    assert _focus_view("COMPILATION FAILED:\nx.c:1: error: y", CONTRACT) is None
    assert _focus_view("[PASS] init_ok\nRESULT 1/1 tests passed (1/1 checks)", CONTRACT) is None


def test_cap_bullets_shortens_each_run():
    text = "TITLE:\n- a\n- b\n- c\n- d\nmiddle\n- e\n- f\nend\n"
    out = _cap_bullets(text, keep=2)
    assert out == ("TITLE:\n- a\n- b\n- [... and 2 more lines like these: same error, same fix ...]\n"
                   "middle\n- e\n- f\nend\n")
    assert _cap_bullets("no bullets\n") == "no bullets\n"


def test_focus_feedback_fills_in_order_and_names_what_is_left_out():
    small = "FIRST HINT: short\n"
    listing = "LONG LIST:\n" + "".join(f"- statement {i} is wrong {'x' * 40}\n" for i in range(10))
    big = "BIG LISTING:\n```c\n" + "y" * 800 + "\n```\n"
    fb = _focus_feedback("HEAD\n", [small, listing, big], "FOCUS: one function\n", 400)
    assert fb.startswith("HEAD\nFIRST HINT: short\nLONG LIST:\n- statement 0")
    assert "statement 1 " in fb and "statement 2 " not in fb and "8 more lines" in fb
    assert "y" * 800 not in fb and FIT_OMIT.format("BIG LISTING") in fb
    assert fb.endswith("FOCUS: one function\n") and len(fb) <= 400
    # everything fits: nothing capped, nothing omitted
    fb = _focus_feedback("HEAD\n", [small, listing, big], "END\n", 5000)
    assert fb == "HEAD\n" + small + listing + big + "END\n"


def test_focus_request_for_a_named_function():
    ask = _focus_request(OUT, CONTRACT, "bme", "init")
    assert "bme_init()" in ask and "new helper" in ask and CONTRACT["init"] in ask
    # without a name: the first function a failing test is named after, as before
    assert "bme_set_config()" in _focus_request(OUT, CONTRACT, "bme")


def test_focus_code_keeps_only_the_focused_api_function_and_helpers():
    from regpilot.agent import _focus_code, _short_read_hints
    code = ('#include "foo.h"\n'
            "static int rd(uint8_t a, uint8_t r, uint8_t *v) { return hal_i2c_read(a, r, v, 1); }\n"
            "int foo_init(foo_dev_t *dev) {\n    uint8_t buf[4];\n"
            "    if (rd(dev->addr, 0x10, buf) != 0) return -1;\n    dev->x = buf[0] | (buf[1] << 8);\n"
            "    return 0;\n}\n"
            "int foo_read(foo_dev_t *dev, int32_t *out) {\n    uint8_t d[2];\n"
            "    if (hal_i2c_read(dev->addr, 0x20, d, 2) != 0) return -1;\n"
            "    *out = (d[0] << 8) | d[1];\n    return 0;\n}\n")
    contract = {"init": "set up", "read": "read the value"}
    own = _focus_code(code, contract, "foo", "read")
    assert "foo_read" in own and "static int rd(" in own and "foo_init" not in own
    out = "  FAIL test_read:9: value 3, want 7\n[FAIL] read\nRESULT 1/2 tests passed (1/2 checks)\n"
    # the one-byte read of foo_init is not the business of a turn that rewrites foo_read
    assert "0x10" in _short_read_hints(out, code, "foo")
    assert _short_read_hints(out, own, "foo") == ""
    assert "0x10" in _short_read_hints(out, _focus_code(code, contract, "foo", "init"), "foo")


def test_focus_code_stub_names_each_function_left_out():
    # bme280-20261115-101056: the history of a one-function turn showed the whole driver,
    # and the reference formulas no longer fit beside it
    from regpilot.agent import FOCUS_STUB, _focus_code, _func_defs, _strip_comments
    code = ("static int helper(int x) { return x + 1; }\n"
            "int foo_init(foo_dev_t *dev) {\n    dev->x = helper(1);\n    return 0;\n}\n"
            "int foo_read(foo_dev_t *dev, int32_t *out) {\n    *out = dev->x;\n    return 0;\n}\n")
    contract = {"init": "set up", "read": "read the value"}
    shown = _focus_code(code, contract, "foo", "read", FOCUS_STUB)
    assert FOCUS_STUB.format("foo_init") in shown and "dev->x = helper(1)" not in shown
    assert "*out = dev->x;" in shown and "static int helper" in shown
    assert len(shown) < len(code)
    # a stub is a comment, never a definition the model could send back in place of the code
    assert set(_func_defs(_strip_comments(shown))) == {"helper", "foo_read"}
