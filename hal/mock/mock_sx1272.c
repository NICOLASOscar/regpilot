/* Register-level SX1272 SPI simulator implementing the SPI half of hal.h (LoRa register page only).
 * Register map and reset values follow Semtech SX1272/73 datasheet rev. 4, table 39 and table 41
 * (p. 90-113).
 *
 * SPI protocol: the HAL handles CS and the R/W bit; hal_spi_read/write receive the register address
 * without the R/W bit. Burst transfers auto-increment the address, except on RegFifo (0x00) where the
 * address stays and the FIFO pointer (RegFifoAddrPtr) auto-increments instead. */
#include "mock_sx1272.h"

#include <string.h>
#include <stdint.h>

#include "../hal.h"
#include "mock_bus.h"

mock_sx1272_t mock_sx1272;

#define R mock_sx1272.regs

static void record(mock_op_t op, uint8_t reg, const uint8_t *data, size_t len) {
    if (mock_log_len >= MOCK_LOG_MAX) return;
    mock_txn_t *t = &mock_log[mock_log_len++];
    t->op = op; t->reg = reg; t->len = len;
    memcpy(t->data, data, len < sizeof t->data ? len : sizeof t->data);
}

/* Read-only registers (writes are ignored and counted). */
static int is_read_only(uint8_t reg) {
    switch (reg) {
        case SX1272_REG_FIFO_RX_CURRENT_ADDR:
        case SX1272_REG_RX_NB_BYTES:
        case SX1272_REG_RX_HEADER_CNT_MSB:
        case SX1272_REG_RX_HEADER_CNT_LSB:
        case SX1272_REG_RX_PACKET_CNT_MSB:
        case SX1272_REG_RX_PACKET_CNT_LSB:
        case SX1272_REG_MODEM_STAT:
        case SX1272_REG_PKT_SNR_VALUE:
        case SX1272_REG_PKT_RSSI_VALUE:
        case SX1272_REG_RSSI_VALUE:
        case SX1272_REG_HOP_CHANNEL:
        case SX1272_REG_FIFO_RX_BYTE_ADDR:
        case SX1272_REG_FEI_MSB:
        case SX1272_REG_FEI_MID:
        case SX1272_REG_FEI_LSB:
        case SX1272_REG_VERSION:
            return 1;
        default:
            return 0;
    }
}

void mock_sx1272_reset(void) {
    memset(&mock_sx1272, 0, sizeof mock_sx1272);

    /* POR state: FSK/OOK mode, Standby (RegOpMode reset 0x01). LoRa reset values from table 41. */
    R[SX1272_REG_OP_MODE] = 0x01;
    R[SX1272_REG_FR_MSB] = 0xE4;            /* 0xE4C000 = 915 MHz */
    R[SX1272_REG_FR_MID] = 0xC0;
    R[SX1272_REG_FR_LSB] = 0x00;
    R[SX1272_REG_PA_CONFIG] = 0x0F;         /* RFIO, OutputPower 15 */
    R[SX1272_REG_PA_RAMP] = 0x19;           /* LowPnTxPllOff = 1, PaRamp 40 us */
    R[SX1272_REG_OCP] = 0x2B;               /* OCP on, Imax 100 mA */
    R[SX1272_REG_LNA] = 0x20;               /* G1 (max gain), boost off */
    R[SX1272_REG_FIFO_TX_BASE_ADDR] = 0x80;
    R[SX1272_REG_FIFO_RX_BASE_ADDR] = 0x00;
    R[SX1272_REG_MODEM_CONFIG1] = 0x08;     /* Bw 125 kHz, CR 4/5, explicit header, CRC off */
    R[SX1272_REG_MODEM_CONFIG2] = 0x74;     /* SF7, AgcAutoOn = 1 */
    R[SX1272_REG_SYMB_TIMEOUT_LSB] = 0x64;
    R[SX1272_REG_PREAMBLE_LSB] = 0x08;
    R[SX1272_REG_PAYLOAD_LENGTH] = 0x01;
    R[SX1272_REG_MAX_PAYLOAD_LENGTH] = 0xFF;
    R[SX1272_REG_DETECT_OPTIMIZE] = 0xC3;   /* AutomaticIFOn = 1, reserved 0x40, DetectionOptimize 0x03 */
    R[SX1272_REG_INVERT_IQ] = 0x26;
    R[SX1272_REG_DETECTION_THRESHOLD] = SX1272_DETECT_THRESH_SF7_TO_SF12;
    R[SX1272_REG_SYNC_WORD] = SX1272_SYNC_WORD_LORA;
    R[SX1272_REG_VERSION] = SX1272_CHIP_VERSION;
    R[SX1272_REG_PA_DAC] = SX1272_PA_DAC_DEFAULT;

    mock_sx1272.tx_done_auto = 1;
    mock_log_clear();
}

void mock_sx1272_set_version(uint8_t version) { R[SX1272_REG_VERSION] = version; }
void mock_sx1272_set_bus_error(int enable) { mock_sx1272.bus_error = enable; }
void mock_sx1272_set_auto_tx_done(int enable) { mock_sx1272.tx_done_auto = enable; }
int mock_sx1272_ro_violations(void) { return mock_sx1272.ro_violations; }

void mock_sx1272_set_rssi(int8_t rssi_dbm) {
    R[SX1272_REG_RSSI_VALUE] = (uint8_t)(rssi_dbm - SX1272_RSSI_OFFSET);
}

static void queue_packet(const uint8_t *data, uint8_t len, int8_t rssi_dbm, int8_t snr_db, int bad_crc) {
    int raw = rssi_dbm - SX1272_RSSI_OFFSET;
    if (snr_db < 0) raw -= snr_db;          /* RSSI = -139 + raw + snr*0.25 for SNR < 0 */
    if (raw < 0) raw = 0;
    if (raw > 255) raw = 255;
    memcpy(mock_sx1272.rx_data, data, len);
    mock_sx1272.rx_len = len;
    mock_sx1272.rx_rssi_raw = (uint8_t)raw;
    mock_sx1272.rx_snr_raw = (int8_t)(snr_db * 4);
    mock_sx1272.rx_crc_error = bad_crc;
    mock_sx1272.rx_pending = 1;
}

void mock_sx1272_inject_rx_packet(const uint8_t *data, uint8_t len, int8_t rssi_dbm, int8_t snr_db) {
    queue_packet(data, len, rssi_dbm, snr_db, 0);
}

void mock_sx1272_inject_rx_packet_bad_crc(const uint8_t *data, uint8_t len, int8_t rssi_dbm, int8_t snr_db) {
    queue_packet(data, len, rssi_dbm, snr_db, 1);
}

static int in_rx_mode(void) {
    uint8_t m = R[SX1272_REG_OP_MODE] & SX1272_OP_MODE_MASK;
    return m == SX1272_MODE_RX_CONT || m == SX1272_MODE_RX_SINGLE;
}

static void deliver_packet(void) {
    uint8_t base = R[SX1272_REG_FIFO_RX_BASE_ADDR];
    for (unsigned i = 0; i < mock_sx1272.rx_len; i++)
        mock_sx1272.fifo[(uint8_t)(base + i)] = mock_sx1272.rx_data[i];
    R[SX1272_REG_FIFO_RX_CURRENT_ADDR] = base;
    R[SX1272_REG_RX_NB_BYTES] = mock_sx1272.rx_len;
    R[SX1272_REG_FIFO_RX_BYTE_ADDR] = (uint8_t)(base + mock_sx1272.rx_len);
    R[SX1272_REG_PKT_RSSI_VALUE] = mock_sx1272.rx_rssi_raw;
    R[SX1272_REG_PKT_SNR_VALUE] = (uint8_t)mock_sx1272.rx_snr_raw;
    uint8_t irq = R[SX1272_REG_IRQ_FLAGS];
    irq |= SX1272_IRQ_RX_DONE | SX1272_IRQ_VALID_HEADER;
    if (mock_sx1272.rx_crc_error) irq |= SX1272_IRQ_CRC_ERROR;
    mock_sx1272.regs[SX1272_REG_IRQ_FLAGS] = irq;
    uint16_t hdr = (uint16_t)((R[SX1272_REG_RX_HEADER_CNT_MSB] << 8) | R[SX1272_REG_RX_HEADER_CNT_LSB]) + 1;
    R[SX1272_REG_RX_HEADER_CNT_MSB] = (uint8_t)(hdr >> 8);
    R[SX1272_REG_RX_HEADER_CNT_LSB] = (uint8_t)hdr;
    if (!mock_sx1272.rx_crc_error) {
        uint16_t pkt = (uint16_t)((R[SX1272_REG_RX_PACKET_CNT_MSB] << 8) | R[SX1272_REG_RX_PACKET_CNT_LSB]) + 1;
        R[SX1272_REG_RX_PACKET_CNT_MSB] = (uint8_t)(pkt >> 8);
        R[SX1272_REG_RX_PACKET_CNT_LSB] = (uint8_t)pkt;
    }
    mock_sx1272.rx_pending = 0;
}

/* Time passes between SPI transfers: events that take time complete when the flags are polled. */
static void poll_events(void) {
    if (mock_sx1272.tx_pending && (R[SX1272_REG_OP_MODE] & SX1272_OP_MODE_MASK) == SX1272_MODE_TX) {
        uint8_t irq = R[SX1272_REG_IRQ_FLAGS];
        irq |= SX1272_IRQ_TX_DONE;
        mock_sx1272.regs[SX1272_REG_IRQ_FLAGS] = irq;
        /* TX returns to Standby by itself (p. 33). */
        R[SX1272_REG_OP_MODE] = (uint8_t)((R[SX1272_REG_OP_MODE] & ~SX1272_OP_MODE_MASK) | SX1272_MODE_STANDBY);
        mock_sx1272.tx_pending = 0;
    }
    if (mock_sx1272.rx_pending && in_rx_mode()) deliver_packet();
}

static void write_op_mode(uint8_t val) {
    uint8_t old = R[SX1272_REG_OP_MODE];
    uint8_t old_mode = old & SX1272_OP_MODE_MASK;
    uint8_t new_mode = val & SX1272_OP_MODE_MASK;
    /* LongRangeMode can only be modified in Sleep; a write in any other mode leaves it unchanged (p. 107).
     * Bits 5:3 are unused (read 0). */
    uint8_t lora = (old_mode == SX1272_MODE_SLEEP) ? (val & SX1272_OP_MODE_LONG_RANGE_MODE)
                                                    : (old & SX1272_OP_MODE_LONG_RANGE_MODE);
    R[SX1272_REG_OP_MODE] = (uint8_t)(lora | (val & SX1272_OP_MODE_ACCESS_SHARED_REG) | new_mode);

    mock_sx1272.tx_pending = 0;
    if (new_mode == SX1272_MODE_SLEEP) {
        /* FIFO is cleared in Sleep; header and packet counters are reset in Sleep (p. 107, p. 110). */
        memset(mock_sx1272.fifo, 0, sizeof mock_sx1272.fifo);
        R[SX1272_REG_RX_HEADER_CNT_MSB] = R[SX1272_REG_RX_HEADER_CNT_LSB] = 0;
        R[SX1272_REG_RX_PACKET_CNT_MSB] = R[SX1272_REG_RX_PACKET_CNT_LSB] = 0;
    } else if (new_mode == SX1272_MODE_TX) {
        mock_sx1272.tx_pending = mock_sx1272.tx_done_auto;
    }
}

static int fifo_accessible(void) {
    return (R[SX1272_REG_OP_MODE] & SX1272_OP_MODE_MASK) != SX1272_MODE_SLEEP;
}

int hal_spi_write(uint8_t reg, const uint8_t *data, size_t len) {
    if (mock_sx1272.bus_error) return -1;
    if (data == NULL || len == 0) return -1;
    record(MOCK_WRITE, reg, data, len);
    for (size_t i = 0; i < len; i++) {
        uint8_t r = (reg == SX1272_REG_FIFO) ? SX1272_REG_FIFO : (uint8_t)(reg + i);
        uint8_t val = data[i];
        if (r == SX1272_REG_FIFO) {
            /* FIFO port: write at FifoAddrPtr, pointer auto-increments (not in Sleep). */
            if (fifo_accessible()) {
                mock_sx1272.fifo[R[SX1272_REG_FIFO_ADDR_PTR]] = val;
                R[SX1272_REG_FIFO_ADDR_PTR]++;
            }
        } else if (is_read_only(r)) {
            mock_sx1272.ro_violations++;
        } else if (r == SX1272_REG_IRQ_FLAGS) {
            R[r] &= (uint8_t)~val;          /* write 1 to clear */
        } else if (r == SX1272_REG_OP_MODE) {
            write_op_mode(val);
        } else {
            R[r] = val;
        }
    }
    return 0;
}

int hal_spi_read(uint8_t reg, uint8_t *data, size_t len) {
    if (mock_sx1272.bus_error) return -1;
    if (data == NULL || len == 0) return -1;
    /* Events (TX completion, packet arrival) show up when RegIrqFlags is polled. */
    if (reg != SX1272_REG_FIFO && reg <= SX1272_REG_IRQ_FLAGS && (size_t)reg + len > SX1272_REG_IRQ_FLAGS)
        poll_events();
    for (size_t i = 0; i < len; i++) {
        if (reg == SX1272_REG_FIFO) {
            if (fifo_accessible()) {
                data[i] = mock_sx1272.fifo[R[SX1272_REG_FIFO_ADDR_PTR]];
                R[SX1272_REG_FIFO_ADDR_PTR]++;
            } else {
                data[i] = 0x00;
            }
        } else {
            data[i] = R[(uint8_t)(reg + i)];
        }
    }
    record(MOCK_READ, reg, data, len);
    return 0;
}
