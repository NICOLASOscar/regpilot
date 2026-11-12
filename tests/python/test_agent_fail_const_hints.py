from regpilot.agent import _contract_reg_hints, _fail_const_hints

HEADER = """
#define D_REG_OP_MODE          0x01
#define D_REG_PKT_RSSI_VALUE   0x1A
#define D_REG_RSSI_VALUE       0x1B
#define D_OP_MODE_LONG_RANGE   0x80  /* bit 7 */
#define D_OP_MODE_LOW_FREQ_ON  0x08  /* bit 3: 1 below some frequency */
"""
CONTRACT = {
    "set_frequency": "Set RF frequency into RegFrf.",
    "read_rssi": "Read current RSSI (RegRssiValue 0x1B).",
}
OUT = ("  FAIL test_set_frequency_registers:86: LowFrequencyOn bit must be set (RegOpMode[3]=1)\n"
       "[FAIL] set_frequency_registers\n"
       "  FAIL test_read_rssi_snr:309: read_rssi = 99, want -37 (RegRssiValue=120)\n"
       "[FAIL] read_rssi_snr\nRESULT 0/2 tests passed (0/2 checks)\n")
BAD = ("int d_set_frequency(void *dev, uint32_t f) { return wr(D_REG_OP_MODE, D_OP_MODE_LONG_RANGE | 0x01); }\n"
       "int8_t d_read_rssi(void *dev) { uint8_t v; rd(D_REG_PKT_RSSI_VALUE, &v); return v - 157; }\n")


def test_unused_constant_named_by_failing_check_is_quoted_with_its_comment():
    h = _fail_const_hints(OUT, BAD, HEADER, CONTRACT, "d")
    assert "d_set_frequency" in h and "LowFrequencyOn" in h
    assert "#define D_OP_MODE_LOW_FREQ_ON  0x08  /* bit 3: 1 below some frequency */" in h
    assert "D_REG_OP_MODE " not in h          # used already
    assert "D_REG_RSSI_VALUE" not in h        # in the contract: left to _contract_reg_hints


def test_used_constant_gives_no_hint():
    good = BAD.replace("| 0x01", "| D_OP_MODE_LOW_FREQ_ON")
    assert "d_set_frequency" not in _fail_const_hints(OUT, good, HEADER, CONTRACT, "d")


def test_suffix_lookalike_register_is_named():
    h = _contract_reg_hints(OUT, BAD, HEADER, CONTRACT, "d")
    assert "D_REG_RSSI_VALUE (0x1B)" in h and "D_REG_PKT_RSSI_VALUE (0x1A) instead" in h
