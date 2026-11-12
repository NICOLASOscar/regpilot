from regpilot.agent import _store_hints

HEADER = """
typedef struct {
    uint8_t mode;
    uint32_t frequency;      /* Hz */
} d_dev_t;

typedef struct { uint8_t len; } d_rx_t;

/* Set the frequency. */
int d_set_frequency(d_dev_t *dev, uint32_t freq_hz);
/* Receive. */
int d_rx(d_dev_t *dev, d_rx_t *rx);
"""
CONTRACT = {"set_frequency": "Set the frequency.", "rx": "Receive."}
FAILED = ("  FAIL test_set_frequency_registers:68: frequency not stored\n"
          "[FAIL] set_frequency_registers\n"
          "  FAIL test_rx_packet:12: rx len = 0, want 5\n[FAIL] rx_packet\nRESULT 0/2 tests passed\n")


def test_names_real_field_and_matching_parameter():
    code = ("int d_set_frequency(d_dev_t *dev, uint32_t freq_hz) { wr(1, freq_hz); return 0; }\n"
            "int d_rx(d_dev_t *dev, d_rx_t *rx) { return 0; }\n")
    hint = _store_hints(FAILED, code, HEADER, CONTRACT, "d")
    assert "d_set_frequency" in hint and "`dev->frequency = freq_hz;`" in hint
    assert "len" not in hint   # a field of another struct, not of the device


def test_silent_when_field_already_assigned_or_test_passes():
    code = ("int d_set_frequency(d_dev_t *dev, uint32_t freq_hz) { dev->frequency = freq_hz; return 0; }\n"
            "int d_rx(d_dev_t *dev, d_rx_t *rx) { return 0; }\n")
    assert _store_hints(FAILED, code, HEADER, CONTRACT, "d") == ""
    bad = "int d_set_frequency(d_dev_t *dev, uint32_t freq_hz) { return 0; }\n"
    assert _store_hints("[PASS] set_frequency_registers\n", bad, HEADER, CONTRACT, "d") == ""


def test_assignment_in_called_helper_counts():
    code = ("static void keep(d_dev_t *dev, uint32_t f) { dev->frequency = f; }\n"
            "int d_set_frequency(d_dev_t *dev, uint32_t freq_hz) { keep(dev, freq_hz); return 0; }\n")
    assert _store_hints(FAILED, code, HEADER, CONTRACT, "d") == ""
