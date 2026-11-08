/* Hand-written acceptance tests for an SX1272 driver (never written by the agent).
 * Expected values come from the SX1272 datasheet rev. 4 register descriptions and
 * LoRa modem calculator (Frf = freq * 2^19 / 32 MHz). All page references below
 * are to the Semtech SX1272 datasheet rev. 4 (March 2013). */
#include <stdio.h>
#include <string.h>
#include <stdint.h>

#include "sx1272.h"
#include "mock_sx1272.h"

static int failures, checks;
#define CHECK(cond, ...) do { checks++; if (!(cond)) { failures++; \
    printf("  FAIL %s:%d: ", __func__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

/* ---------- reference frequency calculation (datasheet p. 93, RegFrf) ---------- */
/* Frf = FRF * 2^19 / 32,000,000 = FRF * 524288 / 32000000 = FRF * 4096 / 250000 */
static uint32_t ref_frf(uint32_t freq_hz) {
    return (uint32_t)(((uint64_t)freq_hz * 524288ULL) / 32000000ULL);
}

static uint8_t ref_frf_msb(uint32_t freq_hz) { return (uint8_t)(ref_frf(freq_hz) >> 16); }
static uint8_t ref_frf_mid(uint32_t freq_hz) { return (uint8_t)(ref_frf(freq_hz) >> 8); }
static uint8_t ref_frf_lsb(uint32_t freq_hz) { return (uint8_t)(ref_frf(freq_hz) & 0xFF); }

/* ---------- tests ---------- */

static void test_init_ok_and_chip_id(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init on a genuine SX1272 must return SX1272_OK");
    CHECK(dev.op_mode == SX1272_MODE_SLEEP, "after init mode must be SLEEP (got %d)", dev.op_mode);
    CHECK((mock_sx1272.regs[REG_OP_MODE] & 0x80) != 0, "LongRangeMode bit must be set in sleep (LoRa mode)");

    mock_sx1272_reset();
    mock_sx1272_set_version(0x12); /* SX1276 */
    CHECK(sx1272_init(&dev) == SX1272_E_CHIP_ID, "chip id 0x12 must be rejected with SX1272_E_CHIP_ID");
}

static void test_init_bus_error_and_params(void) {
    mock_sx1272_reset();
    /* SPI bus errors are signaled by hal_spi_* returning -1. The mock doesn't
     * simulate SPI NACK, but we test NULL pointer handling. */
    CHECK(sx1272_init(NULL) == SX1272_E_PARAM, "NULL dev must give SX1272_E_PARAM");
}

static void test_soft_reset(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");
    mock_log_clear();
    CHECK(sx1272_soft_reset(&dev) == SX1272_OK, "soft_reset failed");
    /* Soft reset writes 0x80 to RegOpMode (bit 7 = 1 triggers POR) */
    CHECK(mock_write_count(REG_OP_MODE) >= 1, "soft reset must write RegOpMode");
    /* Should wait at least 5 ms after POR (datasheet p. 56) */
    CHECK(mock_delay_total_ms >= 5, "after soft reset driver must wait >= 5 ms, got %u", mock_delay_total_ms);
}

static void test_set_frequency_registers(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");
    mock_log_clear();

    /* 868.1 MHz (EU ISM band) */
    uint32_t freq = 868100000;
    CHECK(sx1272_set_frequency(&dev, freq) == SX1272_OK, "set_frequency failed");
    CHECK(dev.frequency == freq, "frequency not stored");

    uint32_t frf = ref_frf(freq);
    CHECK(mock_sx1272.regs[REG_FR_MSB] == ref_frf_msb(freq),
          "RegFrMsb = 0x%02X, want 0x%02X (Frf = %u for %u Hz, p. 93)",
          mock_sx1272.regs[REG_FR_MSB], ref_frf_msb(freq), frf, freq);
    CHECK(mock_sx1272.regs[REG_FR_MID] == ref_frf_mid(freq),
          "RegFrMid = 0x%02X, want 0x%02X", mock_sx1272.regs[REG_FR_MID], ref_frf_mid(freq));
    CHECK(mock_sx1272.regs[REG_FR_LSB] == ref_frf_lsb(freq),
          "RegFrLsb = 0x%02X, want 0x%02X", mock_sx1272.regs[REG_FR_LSB], ref_frf_lsb(freq));

    /* 433.0 MHz */
    freq = 433000000;
    CHECK(sx1272_set_frequency(&dev, freq) == SX1272_OK, "set_frequency failed");
    CHECK(mock_sx1272.regs[REG_FR_MSB] == ref_frf_msb(freq),
          "RegFrMsb = 0x%02X, want 0x%02X for 433 MHz", mock_sx1272.regs[REG_FR_MSB], ref_frf_msb(freq));

    /* Low frequency mode bit should be set for < 525 MHz (p. 92, RegOpMode bit 3) */
    CHECK((mock_sx1272.regs[REG_OP_MODE] & 0x08) != 0,
          "LowFrequencyModeOn bit must be set for 433 MHz (RegOpMode[3]=1)");
}

static void test_set_modem_registers(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");
    mock_log_clear();

    /* BW=125kHz (7), CR=4/5 (1), SF=12, CRC on, explicit header, preamble=8, payload=0 */
    CHECK(sx1272_set_modem(&dev, SX1272_BW_125KHZ, SX1272_CR_4_5, 12,
                           1, 0, 8, 0) == SX1272_OK, "set_modem failed");

    /* RegModemConfig1 (0x1D): BW[7:4]=7, CR[3:1]=1, ImplicitHeader[0]=0 -> 0x72 */
    uint8_t want_mc1 = (SX1272_BW_125KHZ << 4) | (SX1272_CR_4_5 << 1) | 0;
    CHECK(mock_sx1272.regs[REG_MODEM_CONFIG1] == want_mc1,
          "RegModemConfig1 = 0x%02X, want 0x%02X (p. 101)", mock_sx1272.regs[REG_MODEM_CONFIG1], want_mc1);

    /* RegModemConfig2 (0x1E): SF[7:4]=12, CRC[2]=1, SymbTimeout[1:0]=0 -> 0xC4 */
    uint8_t want_mc2 = (12 << 4) | (1 << 2) | 0;
    CHECK(mock_sx1272.regs[REG_MODEM_CONFIG2] == want_mc2,
          "RegModemConfig2 = 0x%02X, want 0x%02X (p. 102)", mock_sx1272.regs[REG_MODEM_CONFIG2], want_mc2);

    /* RegModemConfig3 (0x26): LowDataRateOptimize for SF11/12 with BW=125kHz -> bit 3=1, AGC auto on -> bit 2=1 -> 0x0C */
    CHECK((mock_sx1272.regs[REG_MODEM_CONFIG3] & 0x0C) == 0x0C,
          "RegModemConfig3 must have LowDataRateOptimize=1 and AgcAutoOn=1 for SF12/BW125 (p. 102)");

    /* RegPreambleMsb/Lsb (0x20/0x21) = 8 */
    CHECK(mock_sx1272.regs[REG_PREAMBLE_MSB] == 0x00 && mock_sx1272.regs[REG_PREAMBLE_LSB] == 0x08,
          "Preamble = 0x%02X%02X, want 0x0008 (p. 103)", mock_sx1272.regs[REG_PREAMBLE_MSB], mock_sx1272.regs[REG_PREAMBLE_LSB]);

    /* RegPayloadLength (0x22) = 0 for explicit header */
    CHECK(mock_sx1272.regs[REG_PAYLOAD_LENGTH] == 0x00,
          "RegPayloadLength = 0x%02X, want 0x00 for explicit header", mock_sx1272.regs[REG_PAYLOAD_LENGTH]);

    /* RegDetectOptimize (0x31): SF6=0x05, SF7..SF12=0x03 (p. 104) */
    CHECK(mock_sx1272.regs[REG_DETECT_OPTIMIZE] == 0x03,
          "RegDetectOptimize = 0x%02X, want 0x03 for SF12", mock_sx1272.regs[REG_DETECT_OPTIMIZE]);

    /* RegDetectionThreshold (0x37): SF6=0x0C, SF7..SF12=0x0A (p. 104) */
    CHECK(mock_sx1272.regs[REG_DETECTION_THRESHOLD] == 0x0A,
          "RegDetectionThreshold = 0x%02X, want 0x0A for SF12", mock_sx1272.regs[REG_DETECTION_THRESHOLD]);
}

static void test_set_modem_rejects_bad_args(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");
    mock_log_clear();

    CHECK(sx1272_set_modem(&dev, 10, SX1272_CR_4_5, 7, 1, 0, 8, 0) == SX1272_E_PARAM, "BW=10 must be rejected");
    CHECK(sx1272_set_modem(&dev, SX1272_BW_125KHZ, 5, 7, 1, 0, 8, 0) == SX1272_E_PARAM, "CR=5 must be rejected");
    CHECK(sx1272_set_modem(&dev, SX1272_BW_125KHZ, SX1272_CR_4_5, 5, 1, 0, 8, 0) == SX1272_E_PARAM, "SF=5 must be rejected");
    CHECK(sx1272_set_modem(&dev, SX1272_BW_125KHZ, SX1272_CR_4_5, 13, 1, 0, 8, 0) == SX1272_E_PARAM, "SF=13 must be rejected");
    CHECK(sx1272_set_modem(NULL, SX1272_BW_125KHZ, SX1272_CR_4_5, 7, 1, 0, 8, 0) == SX1272_E_PARAM, "NULL dev must be rejected");
    CHECK(mock_write_count(REG_MODEM_CONFIG1) == 0 && mock_write_count(REG_MODEM_CONFIG2) == 0,
          "rejected config must not touch the bus");
}

static void test_set_tx_power_registers(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");
    mock_log_clear();

    /* PA_BOOST, max_power=7, output_power=15 (max) -> +20 dBm with PaDac=0x87 */
    CHECK(sx1272_set_tx_power(&dev, SX1272_PA_SELECT_PABOOST, 7, 15) == SX1272_OK, "set_tx_power failed");
    CHECK(mock_sx1272.regs[REG_PA_CONFIG] == ((SX1272_PA_SELECT_PABOOST << 7) | (7 << 4) | 15),
          "RegPaConfig = 0x%02X, want 0x%02X (p. 95)", mock_sx1272.regs[REG_PA_CONFIG], (uint8_t)((SX1272_PA_SELECT_PABOOST << 7) | (7 << 4) | 15));
    /* PaDac should be 0x87 for +20 dBm on PA_BOOST (p. 96) */
    CHECK(mock_sx1272.regs[REG_PA_DAC] == 0x87,
          "RegPaDac = 0x%02X, want 0x87 for +20 dBm PA_BOOST", mock_sx1272.regs[REG_PA_DAC]);

    /* RFO pin, max_power=4, output_power=0 -> low power */
    mock_log_clear();
    CHECK(sx1272_set_tx_power(&dev, SX1272_PA_SELECT_RFO, 4, 0) == SX1272_OK, "set_tx_power RFO failed");
    CHECK(mock_sx1272.regs[REG_PA_CONFIG] == ((0 << 7) | (4 << 4) | 0),
          "RegPaConfig = 0x%02X for RFO", mock_sx1272.regs[REG_PA_CONFIG]);
    /* PaDac should be default (0x04) for RFO */
    CHECK(mock_sx1272.regs[REG_PA_DAC] == 0x04,
          "RegPaDac = 0x%02X, want 0x04 for RFO", mock_sx1272.regs[REG_PA_DAC]);
}

static void test_set_lna_registers(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");
    mock_log_clear();

    CHECK(sx1272_set_lna(&dev, 1) == SX1272_OK, "set_lna failed");
    /* LNA gain = 1 (one step down from max), boost on for HF (p. 96) */
    CHECK((mock_sx1272.regs[REG_LNA] & 0xE0) == (1 << 5),
          "RegLna gain bits = 0x%02X, want 0x20 for gain=1", mock_sx1272.regs[REG_LNA] & 0xE0);
    CHECK((mock_sx1272.regs[REG_LNA] & 0x0C) != 0,
          "RegLna HF boost bits should be set");
}

static void test_set_mode_transitions(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");
    mock_log_clear();

    /* Sleep -> Standby */
    CHECK(sx1272_set_mode(&dev, SX1272_MODE_STANDBY) == SX1272_OK, "set_mode STANDBY failed");
    CHECK(dev.op_mode == SX1272_MODE_STANDBY, "mode not updated to STANDBY");
    CHECK((mock_sx1272.regs[REG_OP_MODE] & 0x07) == SX1272_MODE_STANDBY,
          "RegOpMode mode bits = %d, want %d", mock_sx1272.regs[REG_OP_MODE] & 0x07, SX1272_MODE_STANDBY);

    /* Standby -> TX */
    mock_log_clear();
    CHECK(sx1272_set_mode(&dev, SX1272_MODE_TX) == SX1272_OK, "set_mode TX failed");
    CHECK(dev.op_mode == SX1272_MODE_TX, "mode not updated to TX");
    CHECK((mock_sx1272.regs[REG_OP_MODE] & 0x07) == SX1272_MODE_TX,
          "RegOpMode mode bits = %d, want %d", mock_sx1272.regs[REG_OP_MODE] & 0x07, SX1272_MODE_TX);

    /* TX -> RX continuous */
    mock_log_clear();
    CHECK(sx1272_set_mode(&dev, SX1272_MODE_RX_CONT) == SX1272_OK, "set_mode RX_CONT failed");
    CHECK(dev.op_mode == SX1272_MODE_RX_CONT, "mode not updated to RX_CONT");
    CHECK((mock_sx1272.regs[REG_OP_MODE] & 0x07) == SX1272_MODE_RX_CONT,
          "RegOpMode mode bits = %d, want %d", mock_sx1272.regs[REG_OP_MODE] & 0x07, SX1272_MODE_RX_CONT);

    /* RX continuous -> Sleep */
    mock_log_clear();
    CHECK(sx1272_set_mode(&dev, SX1272_MODE_SLEEP) == SX1272_OK, "set_mode SLEEP failed");
    CHECK(dev.op_mode == SX1272_MODE_SLEEP, "mode not updated to SLEEP");
}

static void test_tx_packet(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");

    /* Configure for TX */
    CHECK(sx1272_set_modem(&dev, SX1272_BW_125KHZ, SX1272_CR_4_5, 7, 1, 0, 8, 0) == SX1272_OK, "set_modem failed");
    CHECK(sx1272_set_tx_power(&dev, SX1272_PA_SELECT_PABOOST, 7, 15) == SX1272_OK, "set_tx_power failed");
    CHECK(sx1272_set_frequency(&dev, 868100000) == SX1272_OK, "set_frequency failed");

    mock_log_clear();
    uint8_t payload[] = {0x01, 0x02, 0x03, 0x04, 0x05};
    CHECK(sx1272_tx(&dev, payload, 5) == SX1272_OK, "tx failed");

    /* Verify FIFO write sequence: RegFifoAddrPtr set to TxBase, then 5 bytes to RegFifo */
    CHECK(mock_write_count(REG_FIFO) >= 1, "payload must be written to RegFifo");
    CHECK(mock_first_write_to(REG_FIFO_ADDR_PTR) >= 0, "FifoAddrPtr must be set before FIFO write");
    CHECK(mock_sx1272.regs[REG_PAYLOAD_LENGTH] == 5,
          "RegPayloadLength = %d, want 5", mock_sx1272.regs[REG_PAYLOAD_LENGTH]);
    /* Verify mode change to TX was written */
    CHECK(mock_first_write_to(REG_OP_MODE) >= 0, "OpMode must be written for TX");
    /* Verify TxDone IRQ was handled (mock auto-sets it, driver clears it) */
    CHECK(mock_write_count(REG_IRQ_FLAGS) >= 1,
          "IRQ flags must be written to clear TxDone");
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

    /* Inject a packet: 5 bytes, RSSI=-40 dBm, SNR=10 dB (40 in 0.25 dB steps) */
    uint8_t pkt[] = {0xAA, 0xBB, 0xCC, 0xDD, 0xEE};
    mock_sx1272_inject_rx_packet(pkt, 5, -40, 40);

    mock_log_clear();
    CHECK(sx1272_rx(&dev, &rx) == SX1272_OK, "rx failed on good packet");

    CHECK(rx.len == 5, "rx len = %d, want 5", rx.len);
    CHECK(memcmp(rx.data, pkt, 5) == 0, "rx payload mismatch");
    CHECK(rx.rssi == -40, "rx rssi = %d, want -40", rx.rssi);
    CHECK(rx.snr == 10, "rx snr = %d, want 10 (40 * 0.25)", rx.snr);

    /* Verify FIFO read from RxBaseAddr */
    CHECK(mock_first_write_to(REG_FIFO_ADDR_PTR) >= 0, "FifoAddrPtr must be set to RxBaseAddr before FIFO read");
    CHECK(mock_sx1272.regs[REG_FIFO_ADDR_PTR] == mock_sx1272.fifo_rx_base + 5,
          "FifoAddrPtr should be RxBaseAddr + packet_len after read");

    /* Verify IRQ flags: RxDone and ValidHeader should be set, then cleared */
    CHECK(mock_write_count(REG_IRQ_FLAGS) >= 1, "IRQ flags must be cleared after RxDone");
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

    /* Inject a packet but mock will simulate CRC error by setting the flag */
    uint8_t pkt[] = {0x11, 0x22, 0x33};
    mock_sx1272_inject_rx_packet(pkt, 3, -50, 20);
    /* Manually set CRC error flag for this test */
    mock_sx1272.irq_flags |= SX1272_IRQ_CRC_ERROR;
    mock_sx1272.regs[REG_IRQ_FLAGS] = mock_sx1272.irq_flags;

    mock_log_clear();
    int rc = sx1272_rx(&dev, &rx);
    CHECK(rc == SX1272_E_CRC, "rx must return SX1272_E_CRC on CRC error, got %d", rc);
    /* On CRC error, FIFO should NOT be read (no payload consumed) */
    CHECK(mock_write_count(REG_FIFO_ADDR_PTR) == 0, "FifoAddrPtr must not be changed on CRC error");
}

static void test_read_rssi_snr(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");

    /* Set mock RSSI value (RegRssiValue = RSSI + 157, p. 108) */
    mock_sx1272.regs[REG_RSSI_VALUE] = 120; /* -37 dBm */
    mock_sx1272.rssi_value = 120;

    int8_t rssi = sx1272_read_rssi(&dev);
    CHECK(rssi == -37, "read_rssi = %d, want -37 (RegRssiValue=120)", rssi);

    /* SNR: RegPktSnrValue is signed 0.25 dB steps (p. 108) */
    mock_sx1272.regs[REG_PKT_SNR_VALUE] = 40; /* 10 dB */
    mock_sx1272.pkt_snr = 40;
    /* No direct SNR read function in API, but we can verify the register is readable */
    CHECK(sx1272_read_irq(&dev) >= 0, "read_irq works");
}

static void test_clear_irq(void) {
    sx1272_dev_t dev;
    mock_sx1272_reset();
    CHECK(sx1272_init(&dev) == SX1272_OK, "init failed");

    /* Set some IRQ flags */
    mock_sx1272.irq_flags = SX1272_IRQ_TX_DONE | SX1272_IRQ_RX_DONE | SX1272_IRQ_VALID_HEADER;
    mock_sx1272.regs[REG_IRQ_FLAGS] = mock_sx1272.irq_flags;

    CHECK(sx1272_clear_irq(&dev, SX1272_IRQ_TX_DONE | SX1272_IRQ_RX_DONE) == SX1272_OK, "clear_irq failed");
    CHECK((mock_sx1272.regs[REG_IRQ_FLAGS] & (SX1272_IRQ_TX_DONE | SX1272_IRQ_RX_DONE)) == 0,
          "TX_DONE and RX_DONE must be cleared, got 0x%02X", mock_sx1272.regs[REG_IRQ_FLAGS]);
    CHECK((mock_sx1272.regs[REG_IRQ_FLAGS] & SX1272_IRQ_VALID_HEADER) != 0,
          "VALID_HEADER must remain set");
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