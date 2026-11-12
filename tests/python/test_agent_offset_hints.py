from regpilot.agent import _offset_hints

CONTRACT = {"rx": "Receive.", "read_temp": "Read temperature."}


def _fail(test, msg):
    return f"  FAIL {test}:10: {msg}\n[FAIL] x\nRESULT 0/1 tests passed (0/1 checks)\n"


def test_wrapped_8bit_offset_points_at_constant():
    code = ("int d_rx(d_dev_t *dev, d_rx_t *rx) {\n  int8_t v;\n  rd(0x1A, &v);\n"
            "  rx->rssi = -157 + v; // dBm\n  return 0;\n}\n")
    hint = _offset_hints(_fail("test_rx_packet_success", "rx rssi = 59, want -40"),
                         code, CONTRACT, "d")
    assert "d_rx" in hint and "-157" in hint and "`rx->rssi = -157 + v;`" in hint
    assert "8 bits" in hint


def test_exact_offset_and_offset_in_helper():
    code = ("static int conv(int raw) { return raw - 40; }\n"
            "int d_read_temp(d_dev_t *dev) { int r = 0; rd(1, &r); return conv(r); }\n")
    hint = _offset_hints(_fail("test_read_temp", "temp = -15, want 25"), code, CONTRACT, "d")
    assert "-40" in hint and "return raw - 40;" in hint and "wrapped" not in hint


def test_silent_when_difference_is_not_a_code_constant():
    code = "int d_rx(d_dev_t *dev, d_rx_t *rx) { rx->rssi = -157 + 3; return 0; }\n"
    assert _offset_hints(_fail("test_rx_packet_success", "rx rssi = 59, want -37"),
                         code, CONTRACT, "d") == ""
    # hex register values, multiplied constants and register addresses are not offsets
    code = "int d_rx(d_dev_t *dev, d_rx_t *rx) { rx->len = 2 * n; wr(0x40, 1); return 0; }\n"
    assert _offset_hints(_fail("test_rx_packet_success", "rx len = 10, want 8"),
                         code, CONTRACT, "d") == ""
    assert _offset_hints(_fail("test_rx_packet_success", "RegX = 0x87, want 0x04"),
                         code, CONTRACT, "d") == ""
