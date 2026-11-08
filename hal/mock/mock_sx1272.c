/* Register-level SX1272 SPI simulator implementing the SPI half of hal.h.
 * Register map and reset values follow Semtech SX1272 datasheet rev. 4,
 * section 7 (register description) and table 12-19.
 *
 * SPI protocol: MSB of address byte is R/W bit (0=write, 1=read).
 * HAL handles CS and the R/W bit; hal_spi_read/write receive the
 * register address without the R/W bit. */
#include "mock_sx1272.h"

#include <string.h>
#include <stdint.h>

#include "../hal.h"
#include "mock_bus.h"

mock_sx1272_t mock_sx1272;

static void record(mock_op_t op, uint8_t reg, const uint8_t *data, size_t len) {
    if (mock_log_len >= MOCK_LOG_MAX) return;
    mock_txn_t *t = &mock_log[mock_log_len++];
    t->op = op; t->reg = reg; t->len = len;
    memcpy(t->data, data, len < sizeof t->data ? len : sizeof t->data);
}

/* Read-only registers (writes are ignored and counted). */
static int is_read_only(uint8_t reg) {
    switch (reg) {
        case REG_FIFO:           /* FIFO data port */
        case REG_RX_NB_BYTES:
        case REG_RX_HEADER_CNT_MSB:
        case REG_RX_HEADER_CNT_LSB:
        case REG_RX_PACKET_CNT_MSB:
        case REG_RX_PACKET_CNT_LSB:
        case REG_MODEM_STAT:
        case REG_PKT_SNR_VALUE:
        case REG_PKT_RSSI_VALUE:
        case REG_RSSI_VALUE:
        case REG_HOP_CHANNEL:
        case REG_FEI_MSB:
        case REG_FEI_MID:
        case REG_FEI_LSB:
        case REG_VERSION:
        case REG_FIFO_RX_BYTE_ADDR:
            return 1;
        default:
            return 0;
    }
}

void mock_sx1272_reset(void) {
    memset(&mock_sx1272, 0, sizeof mock_sx1272);

    /* Power-on register defaults (datasheet table 12). */
    mock_sx1272.regs[REG_FIFO] = 0x00;
    mock_sx1272.regs[REG_OP_MODE] = 0x09; /* sleep, FSK, low freq mode off */
    mock_sx1272.regs[REG_FR_MSB] = 0x6C;  /* 434 MHz default */
    mock_sx1272.regs[REG_FR_MID] = 0x80;
    mock_sx1272.regs[REG_FR_LSB] = 0x00;
    mock_sx1272.regs[REG_PA_CONFIG] = 0x4F; /* PA_BOOST, max power, +17 dBm */
    mock_sx1272.regs[REG_PA_RAMP] = 0x09;   /* 40 us */
    mock_sx1272.regs[REG_OCP] = 0x2B;       /* 100 mA */
    mock_sx1272.regs[REG_LNA] = 0x23;       /* max gain, boost on */
    mock_sx1272.regs[REG_FIFO_ADDR_PTR] = 0x00;
    mock_sx1272.regs[REG_FIFO_TX_BASE_ADDR] = 0x00;
    mock_sx1272.regs[REG_FIFO_RX_BASE_ADDR] = 0x00;
    mock_sx1272.regs[REG_IRQ_FLAGS_MASK] = 0x00;
    mock_sx1272.regs[REG_IRQ_FLAGS] = 0x00;
    mock_sx1272.regs[REG_RX_NB_BYTES] = 0x00;
    mock_sx1272.regs[REG_RX_HEADER_CNT_MSB] = 0x00;
    mock_sx1272.regs[REG_RX_HEADER_CNT_LSB] = 0x00;
    mock_sx1272.regs[REG_RX_PACKET_CNT_MSB] = 0x00;
    mock_sx1272.regs[REG_RX_PACKET_CNT_LSB] = 0x00;
    mock_sx1272.regs[REG_MODEM_STAT] = 0x00;
    mock_sx1272.regs[REG_PKT_SNR_VALUE] = 0x00;
    mock_sx1272.regs[REG_PKT_RSSI_VALUE] = 0x00;
    mock_sx1272.regs[REG_RSSI_VALUE] = 0x00;
    mock_sx1272.regs[REG_HOP_CHANNEL] = 0x00;
    mock_sx1272.regs[REG_MODEM_CONFIG1] = 0x72; /* BW=125kHz, CR=4/5, explicit */
    mock_sx1272.regs[REG_MODEM_CONFIG2] = 0x74; /* SF=7, CRC on, timeout=0 */
    mock_sx1272.regs[REG_SYMB_TIMEOUT_LSB] = 0x00;
    mock_sx1272.regs[REG_PREAMBLE_MSB] = 0x00;
    mock_sx1272.regs[REG_PREAMBLE_LSB] = 0x08; /* 8 symbols */
    mock_sx1272.regs[REG_PAYLOAD_LENGTH] = 0x00;
    mock_sx1272.regs[REG_MAX_PAYLOAD_LENGTH] = 0xFF;
    mock_sx1272.regs[REG_HOP_PERIOD] = 0x00;
    mock_sx1272.regs[REG_FIFO_RX_BYTE_ADDR] = 0x00;
    mock_sx1272.regs[REG_MODEM_CONFIG3] = 0x04; /* AGC auto on */
    mock_sx1272.regs[REG_FEI_MSB] = 0x00;
    mock_sx1272.regs[REG_FEI_MID] = 0x00;
    mock_sx1272.regs[REG_FEI_LSB] = 0x00;
    mock_sx1272.regs[REG_DETECT_OPTIMIZE] = 0x03; /* SF7..SF12 */
    mock_sx1272.regs[REG_INVERT_IQ] = 0x27;       /* normal */
    mock_sx1272.regs[REG_DETECTION_THRESHOLD] = 0x0A; /* SF7..SF12 */
    mock_sx1272.regs[REG_SYNC_WORD] = 0x12;       /* LoRa default */
    mock_sx1272.regs[REG_DIO_MAPPING1] = 0x00;
    mock_sx1272.regs[REG_DIO_MAPPING2] = 0x00;
    mock_sx1272.regs[REG_VERSION] = SX1272_CHIP_VERSION;
    mock_sx1272.regs[REG_TCXO] = 0x09;
    mock_sx1272.regs[REG_PA_DAC] = PA_DAC_DEFAULT;
    mock_sx1272.regs[REG_FORMER_TEMP] = 0x00;
    mock_sx1272.regs[REG_BIT_RATE_FRAC] = 0x00;
    mock_sx1272.regs[REG_AGC_REF] = 0x00;
    mock_sx1272.regs[REG_AGC_THRESH1] = 0x00;
    mock_sx1272.regs[REG_AGC_THRESH2] = 0x00;
    mock_sx1272.regs[REG_AGC_THRESH3] = 0x00;
    mock_sx1272.regs[REG_AGC_THRESH4] = 0x00;
    mock_sx1272.regs[REG_AGC_THRESH5] = 0x00;
    mock_sx1272.regs[REG_AGC_STEP1] = 0x00;
    mock_sx1272.regs[REG_AGC_STEP2] = 0x00;
    mock_sx1272.regs[REG_AGC_STEP3] = 0x00;
    mock_sx1272.regs[REG_AGC_STEP4] = 0x00;
    mock_sx1272.regs[REG_AGC_STEP5] = 0x00;
    mock_sx1272.regs[REG_PLL] = 0x00;

    /* Cache commonly accessed registers. */
    mock_sx1272.fifo_tx_base = 0x00;
    mock_sx1272.fifo_rx_base = 0x00;
    mock_sx1272.fifo_addr_ptr = 0x00;
    mock_sx1272.irq_flags = 0x00;
    mock_sx1272.irq_mask = 0x00;
    mock_sx1272.op_mode = 0x09;
    mock_sx1272.modem_config1 = 0x72;
    mock_sx1272.modem_config2 = 0x74;
    mock_sx1272.modem_config3 = 0x04;
    mock_sx1272.payload_len = 0x00;
    mock_sx1272.rx_nb_bytes = 0x00;
    mock_sx1272.rx_header_cnt_msb = 0x00;
    mock_sx1272.rx_header_cnt_lsb = 0x00;
    mock_sx1272.rx_packet_cnt_msb = 0x00;
    mock_sx1272.rx_packet_cnt_lsb = 0x00;
    mock_sx1272.pkt_rssi = 0x00;
    mock_sx1272.pkt_snr = 0x00;
    mock_sx1272.rssi_value = 0x00;
    mock_sx1272.modem_stat = 0x00;
    mock_sx1272.detect_optimize = 0x03;
    mock_sx1272.detection_threshold = 0x0A;
    mock_sx1272.invert_iq = 0x27;
    mock_sx1272.sync_word = 0x12;
    mock_sx1272.dio_mapping1 = 0x00;
    mock_sx1272.dio_mapping2 = 0x00;
    mock_sx1272.version = SX1272_CHIP_VERSION;
    mock_sx1272.frf_msb = 0x6C;
    mock_sx1272.frf_mid = 0x80;
    mock_sx1272.frf_lsb = 0x00;
    mock_sx1272.tcxo = 0x09;
    mock_sx1272.pa_dac = PA_DAC_DEFAULT;
    mock_sx1272.pa_ramp = 0x09;
    mock_sx1272.ocp = 0x2B;
    mock_sx1272.lna = 0x23;
    mock_sx1272.preamble_len = 8;
    mock_sx1272.max_payload_len = 0xFF;
    mock_sx1272.hop_period = 0x00;
    mock_sx1272.symb_timeout = 0x00;
    mock_sx1272.fei_msb = 0x00;
    mock_sx1272.fei_mid = 0x00;
    mock_sx1272.fei_lsb = 0x00;

    mock_sx1272.mock_ro_violations = 0;
    mock_sx1272.mock_tx_done_auto = 1;
    mock_sx1272.mock_rx_packet_ready = 0;
    mock_sx1272.rx_packet_len = 0;
    mock_sx1272.rx_packet_rssi = 0;
    mock_sx1272.rx_packet_snr = 0;

    mock_log_clear();
}

void mock_sx1272_set_version(uint8_t version) {
    mock_sx1272.regs[REG_VERSION] = version;
    mock_sx1272.version = version;
}

void mock_sx1272_inject_rx_packet(const uint8_t *data, uint8_t len, int8_t rssi, int8_t snr) {
    memcpy(mock_sx1272.rx_packet_data, data, len);
    mock_sx1272.rx_packet_len = len;
    mock_sx1272.rx_packet_rssi = rssi;
    mock_sx1272.rx_packet_snr = snr;
    mock_sx1272.mock_rx_packet_ready = 1;
}

void mock_sx1272_set_auto_tx_done(int enable) {
    mock_sx1272.mock_tx_done_auto = enable;
}

int mock_sx1272_ro_violations(void) {
    return mock_sx1272.mock_ro_violations;
}

/* Update cached shadow registers after a write. */
static void update_shadows(uint8_t reg, uint8_t val) {
    switch (reg) {
        case REG_OP_MODE:
            mock_sx1272.op_mode = val;
            break;
        case REG_FR_MSB:
            mock_sx1272.frf_msb = val;
            break;
        case REG_FR_MID:
            mock_sx1272.frf_mid = val;
            break;
        case REG_FR_LSB:
            mock_sx1272.frf_lsb = val;
            break;
        case REG_FIFO_TX_BASE_ADDR:
            mock_sx1272.fifo_tx_base = val;
            break;
        case REG_FIFO_RX_BASE_ADDR:
            mock_sx1272.fifo_rx_base = val;
            break;
        case REG_FIFO_ADDR_PTR:
            mock_sx1272.fifo_addr_ptr = val;
            break;
        case REG_IRQ_FLAGS:
            /* Write 1 to clear IRQ flags */
            mock_sx1272.irq_flags &= ~val;
            mock_sx1272.regs[REG_IRQ_FLAGS] = mock_sx1272.irq_flags;
            break;
        case REG_IRQ_FLAGS_MASK:
            mock_sx1272.irq_mask = val;
            break;
        case REG_MODEM_CONFIG1:
            mock_sx1272.modem_config1 = val;
            break;
        case REG_MODEM_CONFIG2:
            mock_sx1272.modem_config2 = val;
            break;
        case REG_MODEM_CONFIG3:
            mock_sx1272.modem_config3 = val;
            break;
        case REG_PAYLOAD_LENGTH:
            mock_sx1272.payload_len = val;
            break;
        case REG_RX_NB_BYTES:
            mock_sx1272.rx_nb_bytes = val;
            break;
        case REG_RX_HEADER_CNT_MSB:
            mock_sx1272.rx_header_cnt_msb = val;
            break;
        case REG_RX_HEADER_CNT_LSB:
            mock_sx1272.rx_header_cnt_lsb = val;
            break;
        case REG_RX_PACKET_CNT_MSB:
            mock_sx1272.rx_packet_cnt_msb = val;
            break;
        case REG_RX_PACKET_CNT_LSB:
            mock_sx1272.rx_packet_cnt_lsb = val;
            break;
        case REG_PKT_RSSI_VALUE:
            mock_sx1272.pkt_rssi = (int8_t)val;
            break;
        case REG_PKT_SNR_VALUE:
            mock_sx1272.pkt_snr = (int8_t)val;
            break;
        case REG_RSSI_VALUE:
            mock_sx1272.rssi_value = (int8_t)val;
            break;
        case REG_MODEM_STAT:
            mock_sx1272.modem_stat = val;
            break;
        case REG_DETECT_OPTIMIZE:
            mock_sx1272.detect_optimize = val;
            break;
        case REG_DETECTION_THRESHOLD:
            mock_sx1272.detection_threshold = val;
            break;
        case REG_INVERT_IQ:
            mock_sx1272.invert_iq = val;
            break;
        case REG_SYNC_WORD:
            mock_sx1272.sync_word = val;
            break;
        case REG_DIO_MAPPING1:
            mock_sx1272.dio_mapping1 = val;
            break;
        case REG_DIO_MAPPING2:
            mock_sx1272.dio_mapping2 = val;
            break;
        case REG_VERSION:
            mock_sx1272.version = val;
            break;
        case REG_TCXO:
            mock_sx1272.tcxo = val;
            break;
        case REG_PA_DAC:
            mock_sx1272.pa_dac = val;
            break;
        case REG_PA_RAMP:
            mock_sx1272.pa_ramp = val;
            break;
        case REG_OCP:
            mock_sx1272.ocp = val;
            break;
        case REG_LNA:
            mock_sx1272.lna = val;
            break;
        case REG_PREAMBLE_MSB:
            mock_sx1272.preamble_len = (mock_sx1272.preamble_len & 0x00FF) | ((uint16_t)val << 8);
            break;
        case REG_PREAMBLE_LSB:
            mock_sx1272.preamble_len = (mock_sx1272.preamble_len & 0xFF00) | val;
            break;
        case REG_MAX_PAYLOAD_LENGTH:
            mock_sx1272.max_payload_len = val;
            break;
        case REG_HOP_PERIOD:
            mock_sx1272.hop_period = val;
            break;
        case REG_SYMB_TIMEOUT_LSB:
            mock_sx1272.symb_timeout = val;
            break;
        case REG_FEI_MSB:
            mock_sx1272.fei_msb = val;
            break;
        case REG_FEI_MID:
            mock_sx1272.fei_mid = val;
            break;
        case REG_FEI_LSB:
            mock_sx1272.fei_lsb = val;
            break;
        case REG_FIFO_RX_BYTE_ADDR:
            /* Updated on RxDone, handled specially */
            break;
        default:
            break;
    }
}

/* Handle mode transitions. */
static void handle_mode_change(uint8_t old_mode, uint8_t new_mode) {

    if (new_mode == SX1272_MODE_TX && old_mode != SX1272_MODE_TX) {
        /* Entering TX mode: set FIFO addr ptr to TX base, clear IRQ, auto-set TxDone if enabled */
        mock_sx1272.fifo_addr_ptr = mock_sx1272.fifo_tx_base;
        mock_sx1272.regs[REG_FIFO_ADDR_PTR] = (uint8_t)mock_sx1272.fifo_tx_base;
        mock_sx1272.irq_flags = 0x00;
        mock_sx1272.regs[REG_IRQ_FLAGS] = 0x00;
        if (mock_sx1272.mock_tx_done_auto) {
            mock_sx1272.irq_flags |= SX1272_IRQ_TX_DONE;
            mock_sx1272.regs[REG_IRQ_FLAGS] = mock_sx1272.irq_flags;
        }
    } else if (new_mode == SX1272_MODE_RX_CONT && old_mode != SX1272_MODE_RX_CONT) {
        /* Entering RX continuous: set FIFO addr ptr to RX base, clear IRQ */
        mock_sx1272.fifo_addr_ptr = mock_sx1272.fifo_rx_base;
        mock_sx1272.regs[REG_FIFO_ADDR_PTR] = (uint8_t)mock_sx1272.fifo_rx_base;
        mock_sx1272.irq_flags = 0x00;
        mock_sx1272.regs[REG_IRQ_FLAGS] = 0x00;
        /* If a packet was injected, trigger RxDone immediately */
        if (mock_sx1272.mock_rx_packet_ready) {
            mock_sx1272.irq_flags |= SX1272_IRQ_RX_DONE | SX1272_IRQ_VALID_HEADER;
            mock_sx1272.regs[REG_IRQ_FLAGS] = mock_sx1272.irq_flags;
            /* Populate FIFO with injected packet */
            memcpy(mock_sx1272.fifo, mock_sx1272.rx_packet_data, mock_sx1272.rx_packet_len);
            mock_sx1272.rx_nb_bytes = mock_sx1272.rx_packet_len;
            mock_sx1272.regs[REG_RX_NB_BYTES] = mock_sx1272.rx_nb_bytes;
            mock_sx1272.regs[REG_FIFO_RX_BYTE_ADDR] = (uint8_t)mock_sx1272.fifo_rx_base;
            mock_sx1272.pkt_rssi = mock_sx1272.rx_packet_rssi;
            mock_sx1272.regs[REG_PKT_RSSI_VALUE] = (uint8_t)mock_sx1272.pkt_rssi;
            mock_sx1272.pkt_snr = mock_sx1272.rx_packet_snr;
            mock_sx1272.regs[REG_PKT_SNR_VALUE] = (uint8_t)mock_sx1272.pkt_snr;
            mock_sx1272.rx_packet_cnt_lsb++;
            mock_sx1272.regs[REG_RX_PACKET_CNT_LSB] = mock_sx1272.rx_packet_cnt_lsb;
            mock_sx1272.mock_rx_packet_ready = 0;
        }
    }
}

int hal_spi_write(uint8_t reg, const uint8_t *data, size_t len) {
    if (data == NULL || len == 0) return -1;
    record(MOCK_WRITE, reg, data, len);
    uint8_t old_op_mode = mock_sx1272.op_mode & OP_MODE_MASK;
    for (size_t i = 0; i < len; i++) {
        uint8_t r = (uint8_t)(reg + i);
        uint8_t val = data[i];
        if (r == REG_FIFO) {
            /* FIFO write: write to FIFO at current ptr, increment ptr */
            if (mock_sx1272.fifo_addr_ptr < SX1272_FIFO_SIZE) {
                mock_sx1272.fifo[mock_sx1272.fifo_addr_ptr] = val;
                mock_sx1272.fifo_addr_ptr++;
                mock_sx1272.regs[REG_FIFO_ADDR_PTR] = (uint8_t)mock_sx1272.fifo_addr_ptr;
            }
            continue;
        }
        if (is_read_only(r)) {
            mock_sx1272.mock_ro_violations++;
            continue;
        }
        mock_sx1272.regs[r] = val;
        update_shadows(r, val);
    }
    /* Handle mode change if RegOpMode was written */
    if (reg <= REG_OP_MODE && reg + len > REG_OP_MODE) {
        handle_mode_change(old_op_mode, mock_sx1272.op_mode & OP_MODE_MASK);
    }
    return 0;
}

int hal_spi_read(uint8_t reg, uint8_t *data, size_t len) {
    if (data == NULL || len == 0) return -1;

    /* Special handling for FIFO multi-byte read: all bytes come from FIFO register */
    if (reg == REG_FIFO) {
        for (size_t i = 0; i < len; i++) {
            if (mock_sx1272.fifo_addr_ptr < SX1272_FIFO_SIZE) {
                data[i] = mock_sx1272.fifo[mock_sx1272.fifo_addr_ptr];
                mock_sx1272.fifo_addr_ptr++;
                mock_sx1272.regs[REG_FIFO_ADDR_PTR] = (uint8_t)mock_sx1272.fifo_addr_ptr;
            } else {
                data[i] = 0x00;
            }
        }
        record(MOCK_READ, reg, data, len);
        return 0;
    }

    for (size_t i = 0; i < len; i++) {
        uint8_t r = (uint8_t)(reg + i);
        data[i] = mock_sx1272.regs[r];
    }
    record(MOCK_READ, reg, data, len);

    /* Special handling: reading RegIrqFlags in RX mode with packet ready */
    if (reg <= REG_IRQ_FLAGS && reg + len > REG_IRQ_FLAGS) {
        if ((mock_sx1272.op_mode & OP_MODE_MASK) == SX1272_MODE_RX_CONT &&
            mock_sx1272.mock_rx_packet_ready) {
            mock_sx1272.irq_flags |= SX1272_IRQ_RX_DONE | SX1272_IRQ_VALID_HEADER;
            mock_sx1272.regs[REG_IRQ_FLAGS] = mock_sx1272.irq_flags;
            memcpy(mock_sx1272.fifo, mock_sx1272.rx_packet_data, mock_sx1272.rx_packet_len);
            mock_sx1272.rx_nb_bytes = mock_sx1272.rx_packet_len;
            mock_sx1272.regs[REG_RX_NB_BYTES] = mock_sx1272.rx_nb_bytes;
            mock_sx1272.regs[REG_FIFO_RX_BYTE_ADDR] = (uint8_t)mock_sx1272.fifo_rx_base;
            mock_sx1272.pkt_rssi = mock_sx1272.rx_packet_rssi;
            mock_sx1272.regs[REG_PKT_RSSI_VALUE] = (uint8_t)mock_sx1272.pkt_rssi;
            mock_sx1272.pkt_snr = mock_sx1272.rx_packet_snr;
            mock_sx1272.regs[REG_PKT_SNR_VALUE] = (uint8_t)mock_sx1272.pkt_snr;
            mock_sx1272.rx_packet_cnt_lsb++;
            mock_sx1272.regs[REG_RX_PACKET_CNT_LSB] = mock_sx1272.rx_packet_cnt_lsb;
            mock_sx1272.mock_rx_packet_ready = 0;
        }
    }
    return 0;
}