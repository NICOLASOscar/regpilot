from regpilot.agent import _contract_reg_hints

HEADER = """
#define D_REG_FIFO            0x00
#define D_REG_FIFO_ADDR_PTR   0x0D
#define D_REG_IRQ_FLAGS_MASK  0x11
#define D_REG_IRQ_FLAGS       0x12
#define D_REG_RX_BYTE_ADDR    0x25
"""
CONTRACT = {
    "tx": "Write payload to FIFO (RegFifo=0x00), poll RegIrqFlags for TxDone.",
    "rx": "Poll RegIrqFlags, read RegFifoRxCurrentAddr (0x25).",
    "clear_irq": "Clear IRQ flags.",
}
FAILED = "[FAIL] tx_packet\n[FAIL] rx_packet_success\nRESULT 1/3 tests passed\n"


def test_lookalike_register_is_flagged_even_if_a_helper_uses_the_right_one():
    code = ("int d_clear_irq(void *dev, uint8_t m) { return wr(D_REG_IRQ_FLAGS, m); }\n"
            "int d_tx(void *dev, const uint8_t *p, uint8_t n) {\n"
            "    for (uint8_t i = 0; i < n; i++) wr(D_REG_FIFO_ADDR_PTR, p[i]);\n"
            "    rd(D_REG_IRQ_FLAGS_MASK, &f);\n"
            "    return d_clear_irq(dev, 8); }\n")
    hint = _contract_reg_hints("[FAIL] tx_packet\n", code, HEADER, CONTRACT, "d")
    assert "d_tx" in hint and "D_REG_FIFO (0x00)" in hint and "D_REG_IRQ_FLAGS (0x12)" in hint
    assert "D_REG_IRQ_FLAGS_MASK (0x11)" in hint and "DIFFERENT registers" in hint


def test_register_resolved_by_address_and_helper_without_lookalike_counts():
    code = ("int d_clear_irq(void *dev, uint8_t m) { return wr(D_REG_IRQ_FLAGS, m); }\n"
            "int d_rx(void *dev, void *rx) { return d_clear_irq(dev, 0x40); }\n")
    hint = _contract_reg_hints(FAILED, code, HEADER, CONTRACT, "d")
    assert "D_REG_RX_BYTE_ADDR (0x25)" in hint and "D_REG_IRQ_FLAGS (" not in hint


def test_correct_or_passing_functions_give_no_hint():
    code = ("int d_tx(void *dev, const uint8_t *p, uint8_t n) {\n"
            "    wr(D_REG_FIFO, p[0]); rd(D_REG_IRQ_FLAGS, &f); return 0; }\n")
    assert _contract_reg_hints("[FAIL] tx_packet\n", code, HEADER, CONTRACT, "d") == ""
    bad = "int d_tx(void *dev) { rd(D_REG_IRQ_FLAGS_MASK, &f); return 0; }\n"
    assert _contract_reg_hints("[PASS] tx_packet\n", bad, HEADER, CONTRACT, "d") == ""
