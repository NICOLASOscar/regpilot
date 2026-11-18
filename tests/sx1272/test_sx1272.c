/* Hand-written acceptance tests for an SX1272 driver (never written by the agent).
 * Expected values come from the Semtech SX1272/73 datasheet rev. 4 (March 2013), LoRa mode register
 * description (table 41, p. 107-113). "(p. N)" = datasheet page. Frf = freq * 2^19 / 32 MHz (p. 108). */
#include <stdio.h>
#include <string.h>
#include <stdint.h>

#include "sx1272.h"
#include "mock_sx1272.h"

static int failures, checks;
#define CHECK(cond, ...) do { checks++; if (!(cond)) { failures++; \
    printf("  FAIL %s:%d: ", __func__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

#define REG(a) (mock_sx1272.regs[a])

/* ---------- reference frequency calculation (p. 108) ---------- */
static uint32_t ref_frf(uint32_t freq_hz) {
    return (uint32_t)(((uint64_t)freq_hz * 524288ULL) / 32000000ULL);
}

/* ---------- tests ---------- */

static void test_init_ok_and_chip_id(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init on a genuine SX1272 must return SX1272_OK");
    CHECK(dev.op_mode == SX1272_MODE_SLEEP, "after init mode must be SLEEP, got %d, want %d",
          dev.op_mode, SX1272_MODE_SLEEP);
    CHECK((REG(0x01) & 0x87) == 0x80,
          "register 0x01 (RegOpMode) = 0x%02X, want LongRangeMode=1 and Sleep (0x80) (p. 107)", REG(0x01));

    mock_sx1272_reset();
    mock_sx1272_set_version(0x12); /* SX1276 */
    CHECK(sx1272_init(&dev) == SX1272_E_CHIP_ID,
          "register 0x42 (RegVersion) = 0x12 must be rejected with SX1272_E_CHIP_ID, want 0x22 (p. 92)");
}

static void test_init_bus_error_and_params(void) {
    sx1272_dev_t dev;
    int rc;
    mock_sx1272_reset();
    CHECK(sx1272_init(NULL) == SX1272_E_PARAM, "NULL dev must give SX1272_E_PARAM");

    mock_sx1272_set_bus_error(1);
    rc = sx1272_init(&dev);
    CHECK(rc == SX1272_E_BUS, "init on a failing SPI bus returned %d, want %d (SX1272_E_BUS)", rc, SX1272_E_BUS);
    mock_sx1272_set_bus_error(0);

    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");
    mock_sx1272_set_bus_error(1);
    rc = sx1272_set_frequency(&dev, 868000000UL);
    CHECK(rc == SX1272_E_BUS, "set_frequency on a failing bus returned %d, want %d", rc, SX1272_E_BUS);
    mock_sx1272_set_bus_error(0);
}

static void test_soft_reset(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");
    CHECK(sx1272_set_mode(&dev, SX1272_MODE_STANDBY) == SX1272_OK, "set_mode STANDBY failed");
    mock_log_clear();
    CHECK(sx1272_soft_reset(&dev) == SX1272_OK, "soft_reset failed");
    CHECK(mock_write_count(0x01) >= 1, "soft reset must write register 0x01 (RegOpMode)");
    CHECK((REG(0x01) & 0x07) == SX1272_MODE_SLEEP,
          "register 0x01 mode bits = %d after soft reset, want %d (Sleep)", REG(0x01) & 0x07, SX1272_MODE_SLEEP);
    CHECK(dev.op_mode == SX1272_MODE_SLEEP, "dev->op_mode = %d, want SLEEP", dev.op_mode);
    CHECK(mock_delay_total_ms >= 5, "after soft reset driver must wait >= 5 ms (p. 115), got %u, want 5",
          (unsigned)mock_delay_total_ms);
}

static void test_set_frequency_registers(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");
    mock_log_clear();

    /* 868.1 MHz (EU868) */
    uint32_t freq = 868100000UL, frf = ref_frf(freq);
    CHECK(sx1272_set_frequency(&dev, freq) == SX1272_OK, "set_frequency 868.1 MHz failed");
    CHECK(dev.frequency == freq, "dev->frequency = %u, want %u", (unsigned)dev.frequency, (unsigned)freq);
    CHECK(REG(0x06) == (uint8_t)(frf >> 16),
          "register 0x06 (RegFrMsb) = 0x%02X, want 0x%02X (Frf = %u for %u Hz, p. 108)",
          REG(0x06), (unsigned)(uint8_t)(frf >> 16), (unsigned)frf, (unsigned)freq);
    CHECK(REG(0x07) == (uint8_t)(frf >> 8), "register 0x07 (RegFrMid) = 0x%02X, want 0x%02X",
          REG(0x07), (unsigned)(uint8_t)(frf >> 8));
    CHECK(REG(0x08) == (uint8_t)frf, "register 0x08 (RegFrLsb) = 0x%02X, want 0x%02X",
          REG(0x08), (unsigned)(uint8_t)frf);

    /* 915 MHz: Frf = 0xE4C000 (reset value, p. 108) */
    CHECK(sx1272_set_frequency(&dev, 915000000UL) == SX1272_OK, "set_frequency 915 MHz failed");
    CHECK(REG(0x06) == 0xE4 && REG(0x07) == 0xC0 && REG(0x08) == 0x00,
          "registers 0x06..0x08 = %02X %02X %02X, want E4 C0 00 for 915 MHz",
          REG(0x06), REG(0x07), REG(0x08));

    /* The SX1272 has no LowFrequencyModeOn bit: RegOpMode bit 3 is unused and must stay 0 (p. 107). */
    CHECK((REG(0x01) & 0x38) == 0, "register 0x01 bits 5:3 = 0x%02X, want 0 (unused on SX1272)", REG(0x01) & 0x38);

    /* Out-of-band frequencies (valid 860-1020 MHz, p. 1) are rejected without touching the bus */
    mock_log_clear();
    CHECK(sx1272_set_frequency(&dev, 433000000UL) == SX1272_E_PARAM, "433 MHz (SX1276 band) must give SX1272_E_PARAM");
    CHECK(sx1272_set_frequency(&dev, 859999999UL) == SX1272_E_PARAM, "859.999999 MHz must give SX1272_E_PARAM");
    CHECK(sx1272_set_frequency(&dev, 1020000001UL) == SX1272_E_PARAM, "1020.000001 MHz must give SX1272_E_PARAM");
    CHECK(sx1272_set_frequency(NULL, 868000000UL) == SX1272_E_PARAM, "NULL dev must give SX1272_E_PARAM");
    CHECK(mock_write_count(0x06) == 0 && mock_write_count(0x07) == 0 && mock_write_count(0x08) == 0,
          "rejected frequency must not write registers 0x06..0x08");
    CHECK(sx1272_set_frequency(&dev, 860000000UL) == SX1272_OK, "860 MHz (band edge) must be accepted");
    CHECK(sx1272_set_frequency(&dev, 1020000000UL) == SX1272_OK, "1020 MHz (band edge) must be accepted");
}

static void test_set_modem_registers(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");
    mock_log_clear();

    /* BW 125 kHz, CR 4/5, SF12, CRC on, explicit header, preamble 8, payload 0 */
    CHECK(sx1272_set_modem(&dev, SX1272_BW_125KHZ, SX1272_CR_4_5, 12, 1, 0, 8, 0) == SX1272_OK, "set_modem failed");

    /* RegModemConfig1 (0x1D): Bw[7:6]=00, CR[5:3]=001, Implicit[2]=0, RxPayloadCrcOn[1]=1, LowDataRateOptimize[0]=1 -> 0x0B */
    CHECK(REG(0x1D) == 0x0B,
          "register 0x1D (RegModemConfig1) = 0x%02X, want 0x0B (BW125, CR4/5, CRC on, LowDataRateOptimize for SF12, p. 111)",
          REG(0x1D));
    /* RegModemConfig2 (0x1E): SF[7:4]=12, TxCont[3]=0, AgcAutoOn[2]=1 (reset value kept), SymbTimeout[1:0]=0 -> 0xC4 */
    CHECK(REG(0x1E) == 0xC4,
          "register 0x1E (RegModemConfig2) = 0x%02X, want 0xC4 (SF12, AgcAutoOn kept, p. 112)", REG(0x1E));
    CHECK(REG(0x20) == 0x00 && REG(0x21) == 0x08,
          "registers 0x20/0x21 (RegPreamble) = 0x%02X%02X, want 0x0008", REG(0x20), REG(0x21));
    CHECK(REG(0x22) == 0x00, "register 0x22 (RegPayloadLength) = 0x%02X, want 0x00", REG(0x22));
    CHECK((REG(0x31) & 0x07) == 0x03,
          "register 0x31 (RegDetectOptimize) low bits = 0x%02X, want 0x03 for SF12 (p. 113)", REG(0x31) & 0x07);
    CHECK(REG(0x37) == 0x0A,
          "register 0x37 (RegDetectionThreshold) = 0x%02X, want 0x0A for SF12 (p. 113)", REG(0x37));
    CHECK(REG(0x26) == 0x00, "register 0x26 does not exist on SX1272 (no RegModemConfig3), got 0x%02X, want 0x00", REG(0x26));
    CHECK(mock_write_count(0x26) == 0, "driver must not write register 0x26 (no RegModemConfig3 on SX1272)");

    /* BW 500 kHz, CR 4/8, SF7, no CRC, implicit header, payload 20, preamble 12: LDRO must be off */
    CHECK(sx1272_set_modem(&dev, SX1272_BW_500KHZ, SX1272_CR_4_8, 7, 0, 1, 12, 20) == SX1272_OK, "set_modem #2 failed");
    /* Bw=10, CR=100, Implicit=1, CRC=0, LDRO=0 -> 0x80 | 0x20 | 0x04 = 0xA4 */
    CHECK(REG(0x1D) == 0xA4, "register 0x1D (RegModemConfig1) = 0x%02X, want 0xA4 (BW500, CR4/8, implicit header)", REG(0x1D));
    CHECK((REG(0x1E) & 0xF0) == 0x70 && (REG(0x1E) & 0x04) == 0x04,
          "register 0x1E = 0x%02X, want SF7 in [7:4] (0x7_) with AgcAutoOn preserved", REG(0x1E));
    CHECK(REG(0x22) == 20, "register 0x22 (RegPayloadLength) = %d, want 20", REG(0x22));

    /* SF11 at 250 kHz: no LowDataRateOptimize (mandated only at 125 kHz) */
    CHECK(sx1272_set_modem(&dev, SX1272_BW_250KHZ, SX1272_CR_4_6, 11, 1, 0, 8, 0) == SX1272_OK, "set_modem #3 failed");
    CHECK((REG(0x1D) & 0x01) == 0, "register 0x1D bit 0 (LowDataRateOptimize) = 1, want 0 for SF11 at 250 kHz (p. 111)");

    /* SF6: implicit header, detect optimize 0x05, threshold 0x0C (p. 113) */
    CHECK(sx1272_set_modem(&dev, SX1272_BW_125KHZ, SX1272_CR_4_5, 6, 1, 1, 8, 10) == SX1272_OK, "set_modem SF6 failed");
    CHECK((REG(0x31) & 0x07) == 0x05, "register 0x31 (RegDetectOptimize) low bits = 0x%02X, want 0x05 for SF6", REG(0x31) & 0x07);
    CHECK(REG(0x37) == 0x0C, "register 0x37 (RegDetectionThreshold) = 0x%02X, want 0x0C for SF6", REG(0x37));
    CHECK((REG(0x31) & 0xF8) == 0xC0, "register 0x31 upper bits = 0x%02X, want 0xC0 preserved", REG(0x31) & 0xF8);
}

static void test_set_modem_rejects_bad_args(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");
    mock_log_clear();

    CHECK(sx1272_set_modem(&dev, 3, SX1272_CR_4_5, 7, 1, 0, 8, 0) == SX1272_E_PARAM, "BW=3 (reserved) must be rejected");
    CHECK(sx1272_set_modem(&dev, 7, SX1272_CR_4_5, 7, 1, 0, 8, 0) == SX1272_E_PARAM,
          "BW=7 (SX1276 125 kHz code) must be rejected on SX1272");
    CHECK(sx1272_set_modem(&dev, SX1272_BW_125KHZ, 0, 7, 1, 0, 8, 0) == SX1272_E_PARAM, "CR=0 must be rejected");
    CHECK(sx1272_set_modem(&dev, SX1272_BW_125KHZ, 5, 7, 1, 0, 8, 0) == SX1272_E_PARAM, "CR=5 must be rejected");
    CHECK(sx1272_set_modem(&dev, SX1272_BW_125KHZ, SX1272_CR_4_5, 5, 1, 0, 8, 0) == SX1272_E_PARAM, "SF=5 must be rejected");
    CHECK(sx1272_set_modem(&dev, SX1272_BW_125KHZ, SX1272_CR_4_5, 13, 1, 0, 8, 0) == SX1272_E_PARAM, "SF=13 must be rejected");
    CHECK(sx1272_set_modem(&dev, SX1272_BW_125KHZ, SX1272_CR_4_5, 6, 1, 0, 8, 0) == SX1272_E_PARAM,
          "SF6 with explicit header must be rejected (p. 28)");
    CHECK(sx1272_set_modem(&dev, SX1272_BW_125KHZ, SX1272_CR_4_5, 7, 1, 0, 5, 0) == SX1272_E_PARAM,
          "preamble 5 must be rejected (minimum 6, p. 27)");
    CHECK(sx1272_set_modem(&dev, SX1272_BW_125KHZ, SX1272_CR_4_5, 7, 1, 1, 8, 0) == SX1272_E_PARAM,
          "implicit header with payload length 0 must be rejected (p. 112)");
    CHECK(sx1272_set_modem(NULL, SX1272_BW_125KHZ, SX1272_CR_4_5, 7, 1, 0, 8, 0) == SX1272_E_PARAM, "NULL dev must be rejected");
    CHECK(mock_write_count(0x1D) == 0 && mock_write_count(0x1E) == 0,
          "rejected config must not write register 0x1D / 0x1E");
}

static void test_set_tx_power_registers(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");
    mock_log_clear();

    /* PA_BOOST, OutputPower 15 -> +17 dBm; +20 dBm option via RegPaDac = 0x87 (p. 106, p. 108) */
    CHECK(sx1272_set_tx_power(&dev, SX1272_PA_SELECT_PABOOST, 15) == SX1272_OK, "set_tx_power failed");
    CHECK(REG(0x09) == 0x8F, "register 0x09 (RegPaConfig) = 0x%02X, want 0x8F (PaSelect=1, OutputPower=15, bits 6:4 unused)", REG(0x09));
    CHECK(REG(0x5A) == 0x87, "register 0x5A (RegPaDac) = 0x%02X, want 0x87 for +20 dBm on PA_BOOST", REG(0x5A));
    CHECK(mock_write_count(0x0A) == 0, "driver must not touch register 0x0A (RegPaRamp)");

    /* PA_BOOST with less than max power: default PaDac 0x84 */
    CHECK(sx1272_set_tx_power(&dev, SX1272_PA_SELECT_PABOOST, 10) == SX1272_OK, "set_tx_power PA_BOOST 10 failed");
    CHECK(REG(0x09) == 0x8A, "register 0x09 (RegPaConfig) = 0x%02X, want 0x8A", REG(0x09));
    CHECK(REG(0x5A) == 0x84, "register 0x5A (RegPaDac) = 0x%02X, want 0x84 (default) below max power", REG(0x5A));

    /* RFO pin, OutputPower 0 */
    CHECK(sx1272_set_tx_power(&dev, SX1272_PA_SELECT_RFO, 0) == SX1272_OK, "set_tx_power RFO failed");
    CHECK(REG(0x09) == 0x00, "register 0x09 (RegPaConfig) = 0x%02X, want 0x00 for RFO, OutputPower 0", REG(0x09));
    CHECK(REG(0x5A) == 0x84, "register 0x5A (RegPaDac) = 0x%02X, want 0x84 for RFO", REG(0x5A));

    /* RFO with OutputPower 15 must NOT enable the +20 dBm DAC option */
    CHECK(sx1272_set_tx_power(&dev, SX1272_PA_SELECT_RFO, 15) == SX1272_OK, "set_tx_power RFO 15 failed");
    CHECK(REG(0x5A) == 0x84, "register 0x5A (RegPaDac) = 0x%02X, want 0x84 (+20 dBm only on PA_BOOST)", REG(0x5A));

    CHECK(sx1272_set_tx_power(&dev, SX1272_PA_SELECT_PABOOST, 16) == SX1272_E_PARAM, "output_power 16 must be rejected");
    CHECK(sx1272_set_tx_power(&dev, 2, 5) == SX1272_E_PARAM, "pa_select 2 must be rejected");
    CHECK(sx1272_set_tx_power(NULL, SX1272_PA_SELECT_RFO, 5) == SX1272_E_PARAM, "NULL dev must be rejected");
}

static void test_set_lna_registers(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");

    /* Manual gain G3, boost on: RegLna = 011 000 11 = 0x63, AgcAutoOn cleared (p. 109, p. 112) */
    CHECK(sx1272_set_lna(&dev, 3, 1) == SX1272_OK, "set_lna(3,1) failed");
    CHECK(REG(0x0C) == 0x63, "register 0x0C (RegLna) = 0x%02X, want 0x63 (LnaGain G3, LnaBoost 11)", REG(0x0C));
    CHECK((REG(0x1E) & 0x04) == 0, "register 0x1E bit 2 (AgcAutoOn) = 1, want 0 with manual LNA gain");

    /* G1, boost off */
    CHECK(sx1272_set_lna(&dev, 1, 0) == SX1272_OK, "set_lna(1,0) failed");
    CHECK(REG(0x0C) == 0x20, "register 0x0C (RegLna) = 0x%02X, want 0x20 (G1, no boost)", REG(0x0C));

    /* AGC auto: AgcAutoOn = 1, other RegModemConfig2 bits preserved (SF) */
    CHECK(sx1272_set_modem(&dev, SX1272_BW_125KHZ, SX1272_CR_4_5, 9, 1, 0, 8, 0) == SX1272_OK, "set_modem failed");
    CHECK(sx1272_set_lna(&dev, SX1272_LNA_GAIN_AUTO, 0) == SX1272_OK, "set_lna(AUTO) failed");
    CHECK((REG(0x1E) & 0x04) == 0x04, "register 0x1E bit 2 (AgcAutoOn) = 0, want 1 for LNA gain auto");
    CHECK((REG(0x1E) & 0xF0) == 0x90, "register 0x1E SF bits = 0x%02X, want 0x90 (SF9 preserved)", REG(0x1E) & 0xF0);

    CHECK(sx1272_set_lna(&dev, 7, 0) == SX1272_E_PARAM, "gain 7 must be rejected");
    CHECK(sx1272_set_lna(&dev, 1, 2) == SX1272_E_PARAM, "boost 2 must be rejected");
    CHECK(sx1272_set_lna(NULL, 1, 0) == SX1272_E_PARAM, "NULL dev must be rejected");
}

static void test_set_mode_transitions(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");

    static const uint8_t seq[] = { SX1272_MODE_STANDBY, SX1272_MODE_FSTX, SX1272_MODE_FSRX,
                                   SX1272_MODE_RX_CONT, SX1272_MODE_SLEEP };
    for (unsigned i = 0; i < sizeof seq; i++) {
        mock_sx1272.tx_pending = 0;
        CHECK(sx1272_set_mode(&dev, seq[i]) == SX1272_OK, "set_mode %d failed", seq[i]);
        CHECK(dev.op_mode == seq[i], "dev->op_mode = %d, want %d", dev.op_mode, seq[i]);
        CHECK((REG(0x01) & 0x07) == seq[i], "register 0x01 mode bits = %d, want %d", REG(0x01) & 0x07, seq[i]);
        CHECK((REG(0x01) & 0x80) == 0x80, "register 0x01 LongRangeMode bit must be preserved (want 0x80)");
    }
    CHECK(sx1272_set_mode(&dev, 8) == SX1272_E_PARAM, "mode 8 must be rejected");
    CHECK(sx1272_set_mode(NULL, SX1272_MODE_STANDBY) == SX1272_E_PARAM, "NULL dev must be rejected");
}

static void test_tx_packet(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");
    CHECK(sx1272_set_modem(&dev, SX1272_BW_125KHZ, SX1272_CR_4_5, 7, 1, 0, 8, 0) == SX1272_OK, "set_modem failed");
    CHECK(sx1272_set_tx_power(&dev, SX1272_PA_SELECT_PABOOST, 15) == SX1272_OK, "set_tx_power failed");
    CHECK(sx1272_set_frequency(&dev, 868100000UL) == SX1272_OK, "set_frequency failed");

    mock_log_clear();
    uint8_t payload[] = {0x01, 0x02, 0x03, 0x04, 0x05};
    CHECK(sx1272_tx(&dev, payload, 5) == SX1272_OK, "tx failed");

    int p = mock_first_write_to(0x0D), f = mock_first_write_to(0x00);
    CHECK(p >= 0 && f >= 0 && p < f, "register 0x0D (RegFifoAddrPtr) must be written before the FIFO (0x00)");
    CHECK(mock_write_count(0x00) >= 1, "payload must be written to register 0x00 (RegFifo)");
    CHECK(REG(0x22) == 5, "register 0x22 (RegPayloadLength) = %d, want 5", REG(0x22));
    CHECK(mock_sx1272.fifo[dev.fifo_tx_base] == 0x01 && mock_sx1272.fifo[dev.fifo_tx_base + 4] == 0x05,
          "FIFO content at TxBaseAddr wrong, want 01 .. 05");
    int w = mock_first_write_to(0x01);
    CHECK(w >= 0, "register 0x01 (RegOpMode) must be written to start TX");
    CHECK(mock_write_count(0x12) >= 1, "register 0x12 (RegIrqFlags) must be written to clear TxDone");
    CHECK((REG(0x12) & SX1272_IRQ_TX_DONE) == 0, "TxDone still set in register 0x12 (0x%02X), want cleared", REG(0x12));
    CHECK((REG(0x01) & 0x07) == SX1272_MODE_STANDBY, "after TX register 0x01 mode = %d, want %d (Standby)",
          REG(0x01) & 0x07, SX1272_MODE_STANDBY);

    CHECK(sx1272_tx(&dev, NULL, 5) == SX1272_E_PARAM, "NULL data must be rejected");
    CHECK(sx1272_tx(&dev, payload, 0) == SX1272_E_PARAM, "len 0 must be rejected");

    /* No TxDone ever raised: must time out with SX1272_E_BUS, not hang */
    mock_sx1272_set_auto_tx_done(0);
    CHECK(sx1272_tx(&dev, payload, 5) == SX1272_E_BUS, "tx without TxDone must return SX1272_E_BUS");
}

static void test_rx_packet_success(void) {
    sx1272_dev_t dev;
    sx1272_rx_t rx;
    uint8_t buf[255];
    rx.data = buf;

    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");
    CHECK(sx1272_set_modem(&dev, SX1272_BW_125KHZ, SX1272_CR_4_5, 7, 1, 0, 8, 0) == SX1272_OK, "set_modem failed");
    CHECK(sx1272_set_mode(&dev, SX1272_MODE_RX_CONT) == SX1272_OK, "set_mode RX_CONT failed");

    /* 5 bytes, RSSI -40 dBm, SNR +10 dB: raw RegPktRssiValue = 99, raw RegPktSnrValue = 40 (p. 110-111) */
    uint8_t pkt[] = {0xAA, 0xBB, 0xCC, 0xDD, 0xEE};
    mock_sx1272_inject_rx_packet(pkt, 5, -40, 10);

    mock_log_clear();
    CHECK(sx1272_rx(&dev, &rx) == SX1272_OK, "rx failed on good packet");
    CHECK(rx.len == 5, "rx len = %d, want 5", rx.len);
    CHECK(memcmp(rx.data, pkt, 5) == 0, "rx payload mismatch");
    CHECK(REG(0x1A) == 99, "register 0x1A (RegPktRssiValue) = %d, want 99 (-139 + 99 = -40 dBm)", REG(0x1A));
    CHECK(REG(0x19) == 40, "register 0x19 (RegPktSnrValue) = %d, want 40 (10 dB * 4)", REG(0x19));
    CHECK(rx.rssi == -40, "rx rssi = %d, want -40 (-139 + 99, p. 111)", rx.rssi);
    CHECK(rx.snr == 10, "rx snr = %d, want 10 (40 / 4)", rx.snr);

    CHECK(mock_first_write_to(0x0D) >= 0, "register 0x0D (RegFifoAddrPtr) must be set before the FIFO read");
    CHECK(REG(0x10) == REG(0x0F), "register 0x10 (RegFifoRxCurrentAddr) = 0x%02X, want RxBaseAddr 0x%02X", REG(0x10), REG(0x0F));
    CHECK(REG(0x0D) == (uint8_t)(REG(0x10) + 5),
          "register 0x0D (RegFifoAddrPtr) = 0x%02X after reading, want 0x%02X (RxCurrentAddr + 5)", REG(0x0D), (uint8_t)(REG(0x10) + 5));
    CHECK((REG(0x12) & (SX1272_IRQ_RX_DONE | SX1272_IRQ_VALID_HEADER)) == 0,
          "register 0x12 (RegIrqFlags) = 0x%02X, want RxDone/ValidHeader cleared after rx", REG(0x12));

    /* Negative SNR: -8 dB -> raw 0xE0; RSSI = -139 + raw + snr (p. 111) */
    mock_sx1272_inject_rx_packet(pkt, 3, -100, -8);
    CHECK(sx1272_rx(&dev, &rx) == SX1272_OK, "rx failed on 2nd packet");
    CHECK(REG(0x19) == 0xE0, "register 0x19 (RegPktSnrValue) = 0x%02X, want 0xE0 (-8 dB, two's complement)", REG(0x19));
    CHECK(rx.snr == -8, "rx snr = %d, want -8", rx.snr);
    CHECK(rx.rssi == -100, "rx rssi = %d, want -100 (-139 + raw + SNR for SNR < 0)", rx.rssi);
    CHECK(rx.len == 3, "rx len = %d, want 3", rx.len);

    CHECK(sx1272_rx(&dev, NULL) == SX1272_E_PARAM, "NULL rx must be rejected");
}

static void test_rx_packet_crc_error(void) {
    sx1272_dev_t dev;
    sx1272_rx_t rx;
    uint8_t buf[255];
    rx.data = buf;

    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");
    CHECK(sx1272_set_modem(&dev, SX1272_BW_125KHZ, SX1272_CR_4_5, 7, 1, 0, 8, 0) == SX1272_OK, "set_modem failed");
    CHECK(sx1272_set_mode(&dev, SX1272_MODE_RX_CONT) == SX1272_OK, "set_mode RX_CONT failed");

    uint8_t pkt[] = {0x11, 0x22, 0x33};
    mock_sx1272_inject_rx_packet_bad_crc(pkt, 3, -50, 5);

    mock_log_clear();
    int rc = sx1272_rx(&dev, &rx);
    CHECK(rc == SX1272_E_CRC, "rx returned %d on payload CRC error, want %d (SX1272_E_CRC)", rc, SX1272_E_CRC);
    CHECK(mock_write_count(0x0D) == 0, "register 0x0D (RegFifoAddrPtr) must not be written on CRC error");
    CHECK((REG(0x12) & (SX1272_IRQ_RX_DONE | SX1272_IRQ_CRC_ERROR)) == 0,
          "register 0x12 (RegIrqFlags) = 0x%02X, want RxDone and PayloadCrcError cleared after CRC error", REG(0x12));
}

static void test_read_rssi_snr(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");

    /* RegRssiValue (0x1B): dBm = -139 + value (p. 111) */
    REG(0x1B) = 120;
    int8_t rssi = sx1272_read_rssi(&dev);
    CHECK(rssi == -19, "read_rssi = %d, want -19 (register 0x1B = 120, -139 + 120)", rssi);

    mock_sx1272_set_rssi(-90); /* raw 49 */
    CHECK(REG(0x1B) == 49, "mock RegRssiValue = %d, want 49", REG(0x1B));
    rssi = sx1272_read_rssi(&dev);
    CHECK(rssi == -90, "read_rssi = %d, want -90", rssi);

    CHECK(sx1272_read_rssi(NULL) == -128, "read_rssi(NULL) must return -128");
    mock_sx1272_set_bus_error(1);
    CHECK(sx1272_read_rssi(&dev) == -128, "read_rssi on a failing bus must return -128");
    mock_sx1272_set_bus_error(0);

    REG(0x12) = SX1272_IRQ_VALID_HEADER | SX1272_IRQ_CAD_DONE;
    CHECK(sx1272_read_irq(&dev) == (SX1272_IRQ_VALID_HEADER | SX1272_IRQ_CAD_DONE),
          "read_irq = 0x%02X, want 0x14 (register 0x12)", sx1272_read_irq(&dev));
}

static void test_clear_irq(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");

    REG(0x12) = SX1272_IRQ_TX_DONE | SX1272_IRQ_RX_DONE | SX1272_IRQ_VALID_HEADER;
    CHECK(sx1272_clear_irq(&dev, SX1272_IRQ_TX_DONE | SX1272_IRQ_RX_DONE) == SX1272_OK, "clear_irq failed");
    CHECK((REG(0x12) & (SX1272_IRQ_TX_DONE | SX1272_IRQ_RX_DONE)) == 0,
          "register 0x12 (RegIrqFlags) = 0x%02X, want TxDone and RxDone cleared (write 1 to clear, p. 110)", REG(0x12));
    CHECK((REG(0x12) & SX1272_IRQ_VALID_HEADER) != 0, "register 0x12 ValidHeader must remain set, got 0x%02X, want 0x10", REG(0x12));
    CHECK(sx1272_clear_irq(NULL, 1) == SX1272_E_PARAM, "NULL dev must be rejected");
}

int main(void) {
    struct { const char *name; void (*fn)(void); } tests[] = {
        {"init_ok_and_chip_id", test_init_ok_and_chip_id},
        {"init_bus_error_and_params", test_init_bus_error_and_params},
        {"soft_reset", test_soft_reset},
        {"set_frequency_registers", test_set_frequency_registers},
        {"set_modem_registers", test_set_modem_registers},
        {"set_modem_rejects_bad_args", test_set_modem_rejects_bad_args},
        {"set_tx_power_registers", test_set_tx_power_registers},
        {"set_lna_registers", test_set_lna_registers},
        {"set_mode_transitions", test_set_mode_transitions},
        {"tx_packet", test_tx_packet},
        {"rx_packet_success", test_rx_packet_success},
        {"rx_packet_crc_error", test_rx_packet_crc_error},
        {"read_rssi_snr", test_read_rssi_snr},
        {"clear_irq", test_clear_irq},
    };
    int n = sizeof tests / sizeof tests[0], passed = 0;
    for (int i = 0; i < n; i++) {
        int before = failures;
        tests[i].fn();
        int ok = failures == before;
        passed += ok;
        printf("[%s] %s\n", ok ? "PASS" : "FAIL", tests[i].name);
    }
    printf("RESULT %d/%d tests passed (%d/%d checks)\n", passed, n, checks - failures, checks);
    return passed == n ? 0 : 1;
}
