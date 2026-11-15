from regpilot.agent import CODE_BLOCK, _main_block, _regression_note, _score

BEST = ("[PASS] init_ok_and_chip_id\n  FAIL test_rx_packet_success:262: rx rssi = 59, want -40\n"
        "[FAIL] rx_packet_success\nRESULT 13/14 tests passed (89/90 checks)\n")
WORSE = "[PASS] init_ok_and_chip_id\n[FAIL] set_mode\nRESULT 3/14 tests passed (40/90 checks)\n"
COMPILE = "COMPILATION FAILED:\nsx1272.c:92:21: error: passing argument 2 makes pointer\n"
HANG = "[HANG] tx_packet: TESTS TIMED OUT after 10 s\n[PASS] init_ok_and_chip_id\n"


def test_score_ranks_finished_runs_by_tests_then_checks():
    assert _score(BEST) == (13, 89)
    assert _score(WORSE) < _score(BEST)
    assert _score("RESULT 13/14 tests passed (87/90 checks)") < _score(BEST)


def test_unfinished_runs_rank_below_any_finished_run():
    assert _score(COMPILE) == _score(HANG) == (-1, -1)
    assert _score(COMPILE) < _score("RESULT 0/14 tests passed (0/90 checks)")


def test_regression_note_names_both_attempts_and_shows_best_failures():
    note = _regression_note(6, COMPILE, 5, BEST)
    assert "attempt 6" in note and "attempt 5" in note and "DISCARDED" in note
    assert "error: passing argument 2" in note           # what broke is still shown
    assert "rx rssi = 59, want -40" in note              # failures of the restored code
    assert "RESULT 13/14 tests passed (89/90 checks)" in note


def test_regression_note_truncates_the_discarded_output():
    long = "".join(f"  FAIL test_x:{i}: bad value {i}\n" for i in range(200))
    note = _regression_note(7, long, 5, BEST, limit=300)
    assert "[...]" in note and len(note) < 300 + len(BEST) + 800


def test_restored_answer_is_a_parsable_code_block():
    code = '#include "sx1272.h"\nint sx1272_init(sx1272_dev_t *dev) {\n    return 0;\n}\n'
    content = f"```c\n{code.rstrip()}\n```"
    m = _main_block(content)
    assert m and m.group(1).strip() == code.strip() and CODE_BLOCK.search(content)


def test_clip_keeps_the_result_line_of_a_long_failure_list():
    from regpilot.agent import _clip
    long = ("[PASS] init\n" + "".join(f"  FAIL test_x:{i}: bad value {i}\n" for i in range(200))
            + "RESULT 3/14 tests passed (40/90 checks)\nCOMPILER WARNINGS:\nw")
    out = _clip(long, 500)
    assert len(out) <= 500 and out.startswith("[PASS] init")
    assert out.endswith("RESULT 3/14 tests passed (40/90 checks)") and _score(out) == (3, 40)
    assert _clip("short", 500) == "short" and _clip("x" * 900, 500) == "x" * 500


def test_first_compile_error_is_fixed_in_place_second_rolls_back():
    from regpilot.agent import _rolls_back
    best = _score(BEST)
    assert not _rolls_back(COMPILE, best, 1)    # model sees its broken code and the error
    assert _rolls_back(COMPILE, best, 2)        # still broken after a fix: restore best
    assert _rolls_back(WORSE, best, 0) and _rolls_back(HANG, best, 0)
    assert not _rolls_back(COMPILE, None, 3) and not _rolls_back(BEST, best, 0)


def test_first_crash_is_fixed_in_place_second_rolls_back():
    # mac bme280-20261115-022100: attempts 5-7 each overran a buffer in a rewritten init and
    # were each rolled back to the one-byte-read code, so the overrun was never fixed
    from regpilot.agent import _rolls_back
    crash = ("[CRASH] init_ok_and_chip_id: AddressSanitizer stack-buffer-overflow\n"
             "Your driver crashed in bme280_init() at bme280.c:34\n")
    best = _score(BEST)
    assert not _rolls_back(crash, best, 1)      # model sees its code and the crashing line
    assert _rolls_back(crash, best, 2)          # crash after a compile error or another crash
    assert _rolls_back(HANG, best, 1)           # a hang names no statement: still discarded


def test_clip_keeps_every_test_status_line_and_a_check_of_each_failing_test():
    # mac bme280-20261115-091205: the cut hid `[FAIL] read_compensation` for 5 attempts,
    # so the one-function turns never went to the read function
    from regpilot.agent import _clip, _focus_view
    long = ("[PASS] init_ok\n"
            + "".join(f"  FAIL test_calibration_words:{i}: word {i} got 1 want 2 {'x' * 60}\n" for i in range(30))
            + "[FAIL] calibration_words\n[PASS] soft_reset\n"
            + "".join(f"  FAIL check_measurement:{i}: value {i} got 1 want 2 {'x' * 60}\n" for i in range(30))
            + "[FAIL] read_compensation\n  FAIL test_read_uses_burst:171: one burst\n[FAIL] read_uses_burst\n"
            + "RESULT 2/5 tests passed (10/71 checks)\nbme.c:15:66: runtime error: signed integer overflow")
    out = _clip(long, 1200)
    assert len(out) <= 1200 and out.endswith("RESULT 2/5 tests passed (10/71 checks)")
    for line in ("[PASS] init_ok", "[FAIL] calibration_words", "[PASS] soft_reset",
                 "[FAIL] read_compensation", "[FAIL] read_uses_burst",
                 "FAIL check_measurement:0:", "FAIL test_read_uses_burst:171:",
                 "FAIL test_calibration_words:5:"):
        assert line in out, line
    assert "check_measurement:29:" not in out and "[..." in out
    contract = {"init": "", "soft_reset": "", "read": ""}
    assert _focus_view(out, contract, {"init": 1})[0] == "read"
