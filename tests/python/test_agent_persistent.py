from regpilot.agent import _fail_streaks, _persistent_fails

CONTRACT = {"set_frequency": "Set RF center frequency.", "set_tx_power": "Set TX power.",
            "rx": "Receive a packet."}


def _out(*fails: str, result: bool = True) -> str:
    body = "".join(f"  FAIL {f}\n" for f in fails)
    return "[PASS] init\n" + body + ("RESULT 1/3 tests passed (5/9 checks)\n" if result else "")


def test_streak_counts_consecutive_failures_of_the_same_check():
    s = _fail_streaks(_out("test_set_frequency_registers:68: frequency not stored",
                           "test_set_tx_power_registers:166: RegPaDac = 0x87, want 0x04"), {})
    s = _fail_streaks(_out("test_set_frequency_registers:68: frequency not stored"), s)
    assert s == {"test_set_frequency_registers:68": 2}   # the fixed check drops out


def test_unfinished_run_keeps_previous_streaks():
    s = {"test_rx_packet_success:262": 3}
    assert _fail_streaks("COMPILATION FAILED:\nx.c:1: error: boom", s) == s
    assert _fail_streaks(_out("test_rx_packet_success:262: x", result=False), s) == s


def test_persistent_fails_names_function_and_count_only_for_repeats():
    o1 = _out("test_set_frequency_registers:68: frequency not stored",
              "test_rx_packet_success:262: rx rssi = 59, want -40")
    s = _fail_streaks(o1, {})
    assert _persistent_fails(o1, s, CONTRACT, "sx1272") == ""   # first failure: nothing new to say
    o2 = _out("test_set_frequency_registers:68: frequency not stored",
              "test_rx_packet_success:262: rx rssi = 58, want -40",
              "test_set_tx_power_registers:166: RegPaDac = 0x87, want 0x04")
    s = _fail_streaks(o2, s)
    txt = _persistent_fails(o2, s, CONTRACT, "sx1272")
    assert txt.startswith("STILL FAILING")
    assert "- sx1272_set_frequency: frequency not stored (failed 2 attempts in a row)" in txt
    assert "- sx1272_rx: rx rssi = 58, want -40 (failed 2 attempts in a row)" in txt  # latest message
    assert "PaDac" not in txt   # new failure, already in the test output


def test_persistent_fails_on_a_focus_view_uses_streaks_of_the_full_run():
    # Focus turns feed _persistent_fails the one-function view of the output while the
    # streaks were counted on the full output: the repeated checks of the focused
    # function must still be named (mac bme280-20261115-003051: focus on init at every
    # fix turn, calibration checks failed again and again, and the section was not sent).
    from regpilot.agent import _focus_view
    contract = {"init": "Check the id, read the calibration.", "read": "Read and compensate."}
    full1 = ("[PASS] init_ok\n  FAIL test_calibration_words:81: dig_T: got 1 want 2\n"
             "[FAIL] calibration_words\n  FAIL check_measurement:148: t = 5, want 6\n"
             "[FAIL] read_compensation\nRESULT 1/3 tests passed (2/5 checks)\n")
    full2 = full1.replace("got 1 want 2", "got 1 want 2").replace("t = 5, want 6", "t = 7, want 6")
    s = _fail_streaks(full1, {})
    s = _fail_streaks(full2, s)
    fn, view = _focus_view(full2, contract)
    assert fn == "init"
    txt = _persistent_fails(view, s, contract, "bme280")
    assert "dig_T: got 1 want 2 (failed 2 attempts in a row)" in txt
    assert "t = 7" not in txt   # belongs to the other function's test, cut from the view
