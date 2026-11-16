/* SX1272 driver API contract (written by humans; the agent implements sx1272.c).
 * Bus access must go through hal.h. Datasheet: Semtech SX1272 rev. 4, March 2013.
 * LoRa mode only; FSK/OOK not supported. */
#ifndef SX1272_H
#define SX1272_H

#include <stdint.h>
#include <stddef.h>

#include "hal.h"

#define SX1272_OK           0
#define SX1272_E_BUS       -1  /* a HAL call failed */
#define SX1272_E_CHIP_ID   -2  /* RegVersion (0x42) != 0x22 */
#define SX1272_E_PARAM     -3  /* NULL pointer or out-of-range argument */
#define SX1272_E_CRC       -4  /* payload CRC error on receive */

/* LoRa bandwidth encodings (RegModemConfig1[7:4], datasheet table 17). */
#define SX1272_BW_7_8KHZ    0
#define SX1272_BW_10_4KHZ   1
#define SX1272_BW_15_6KHZ   2
#define SX1272_BW_20_8KHZ   3
#define SX1272_BW_31_25KHZ  4
#define SX1272_BW_41_7KHZ   5
#define SX1272_BW_62_5KHZ   6
#define SX1272_BW_125KHZ    7
#define SX1272_BW_250KHZ    8
#define SX1272_BW_500KHZ    9

/* LoRa coding rate encodings (RegModemConfig1[3:1], datasheet table 17). */
#define SX1272_CR_4_5       1
#define SX1272_CR_4_6       2
#define SX1272_CR_4_7       3
#define SX1272_CR_4_8       4

/* Spreading factor (RegModemConfig2[7:4], datasheet table 17): 6..12. */
#define SX1272_SF_MIN       6
#define SX1272_SF_MAX       12

/* OpMode values (RegOpMode[2:0], datasheet table 12). */
#define SX1272_MODE_SLEEP       0
#define SX1272_MODE_STANDBY     1
#define SX1272_MODE_FSTX        2
#define SX1272_MODE_TX          3
#define SX1272_MODE_FSRX        4
#define SX1272_MODE_RX_CONT     5
#define SX1272_MODE_RX_CONTINUOUS SX1272_MODE_RX_CONT   /* alias of RX_CONT */
#define SX1272_MODE_RX_SINGLE   6
#define SX1272_MODE_CAD         7

/* RegPaConfig PaSelect bit (datasheet table 14). */
#define SX1272_PA_SELECT_RFO    0
#define SX1272_PA_SELECT_PABOOST 1

/* IRQ flags (RegIrqFlags, datasheet table 19). */
#define SX1272_IRQ_RX_TIMEOUT   0x80
#define SX1272_IRQ_RX_DONE      0x40
#define SX1272_IRQ_CRC_ERROR    0x20
#define SX1272_IRQ_VALID_HEADER 0x10
#define SX1272_IRQ_TX_DONE      0x08
#define SX1272_IRQ_CAD_DONE     0x04
#define SX1272_IRQ_FHSS_CHANGE  0x02
#define SX1272_IRQ_CAD_DETECTED 0x01

/* Register addresses (datasheet table 12). */
#define SX1272_REG_FIFO                   0x00
#define SX1272_REG_OP_MODE                0x01
#define SX1272_REG_FR_MSB                 0x06
#define SX1272_REG_FR_MID                 0x07
#define SX1272_REG_FR_LSB                 0x08
#define SX1272_REG_PA_CONFIG              0x09
#define SX1272_REG_PA_RAMP                0x5A
#define SX1272_REG_OCP                    0x0B
#define SX1272_REG_LNA                    0x0C
#define SX1272_REG_FIFO_ADDR_PTR          0x0D
#define SX1272_REG_FIFO_TX_BASE_ADDR      0x0E
#define SX1272_REG_FIFO_RX_BASE_ADDR      0x0F
#define SX1272_REG_FIFO_RX_CURRENT_ADDR   0x10  /* RegFifoRxCurrentAddr (datasheet name) */
#define SX1272_REG_IRQ_FLAGS_MASK         0x11
#define SX1272_REG_IRQ_FLAGS              0x12
#define SX1272_REG_RX_NB_BYTES            0x13
#define SX1272_REG_RX_HEADER_CNT_MSB      0x14
#define SX1272_REG_RX_HEADER_CNT_LSB      0x15
#define SX1272_REG_RX_PACKET_CNT_MSB      0x16
#define SX1272_REG_RX_PACKET_CNT_LSB      0x17
#define SX1272_REG_MODEM_STAT             0x18
#define SX1272_REG_PKT_SNR_VALUE          0x19
#define SX1272_REG_PKT_RSSI_VALUE         0x1A
#define SX1272_REG_RSSI_VALUE             0x1B
#define SX1272_REG_HOP_CHANNEL            0x1C
#define SX1272_REG_MODEM_CONFIG1          0x1D
#define SX1272_REG_MODEM_CONFIG2          0x1E
#define SX1272_REG_SYMB_TIMEOUT_LSB       0x1F
#define SX1272_REG_PREAMBLE_MSB           0x20
#define SX1272_REG_PREAMBLE_LSB           0x21
#define SX1272_REG_PAYLOAD_LENGTH         0x22
#define SX1272_REG_MAX_PAYLOAD_LENGTH     0x23
#define SX1272_REG_HOP_PERIOD             0x24
#define SX1272_REG_FIFO_RX_BYTE_ADDR      0x25
#define SX1272_REG_MODEM_CONFIG3          0x26
#define SX1272_REG_DETECT_OPTIMIZE        0x31
#define SX1272_REG_INVERT_IQ              0x33
#define SX1272_REG_DETECTION_THRESHOLD    0x37
#define SX1272_REG_SYNC_WORD              0x39
#define SX1272_REG_DIO_MAPPING1           0x40
#define SX1272_REG_DIO_MAPPING2           0x41
#define SX1272_REG_VERSION                0x42
#define SX1272_REG_TCXO                   0x4B
#define SX1272_REG_PA_DAC                 0x4D
#define SX1272_REG_FORMER_TEMP            0x5B
#define SX1272_REG_BIT_RATE_FRAC          0x5D
#define SX1272_REG_AGC_REF                0x61
#define SX1272_REG_AGC_THRESH1            0x62
#define SX1272_REG_AGC_THRESH2            0x63
#define SX1272_REG_AGC_THRESH3            0x64
#define SX1272_REG_AGC_THRESH4            0x65
#define SX1272_REG_AGC_THRESH5            0x66
#define SX1272_REG_AGC_STEP1              0x67
#define SX1272_REG_AGC_STEP2              0x68
#define SX1272_REG_AGC_STEP3              0x69
#define SX1272_REG_AGC_STEP4              0x6A
#define SX1272_REG_AGC_STEP5              0x6B
#define SX1272_REG_PLL                    0x70
#define SX1272_REG_FEI_MSB                0x28
#define SX1272_REG_FEI_MID                0x29
#define SX1272_REG_FEI_LSB                0x2A

/* OpMode bits (datasheet table 12). */
#define SX1272_OP_MODE_LONG_RANGE_MODE    0x80  /* bit 7: 1 = LoRa */
#define SX1272_CHIP_VERSION               0x22
#define SX1272_OP_MODE_ACCESS_SHARED_REG  0x40  /* bit 6 */
#define SX1272_OP_MODE_LOW_FREQ_MODE_ON   0x08  /* bit 3: 1 for <525 MHz */
#define SX1272_OP_MODE_MASK               0x07  /* bits 2:0 = mode */

/* ModemConfig1 bits (datasheet table 17). */
#define SX1272_MC1_BW_MASK                0xF0
#define SX1272_MC1_CR_MASK                0x0E
#define SX1272_MC1_IMPLICIT_HEADER        0x01

/* ModemConfig2 bits (datasheet table 17). */
#define SX1272_MC2_SF_MASK                0xF0
#define SX1272_MC2_TX_CONTINUOUS          0x08
#define SX1272_MC2_RX_PAYLOAD_CRC         0x04
#define SX1272_MC2_SYM_TIMEOUT_MSB        0x03

/* ModemConfig3 bits (datasheet table 18). */
#define SX1272_MC3_LOW_DATA_RATE_OPT      0x08
#define SX1272_MC3_AGC_AUTO_ON            0x04

/* PaConfig bits (datasheet table 14). */
#define SX1272_PA_CONFIG_PA_SELECT        0x80
#define SX1272_PA_CONFIG_MAX_POWER        0x70
#define SX1272_PA_CONFIG_OUTPUT_POWER     0x0F

/* PaDac values (datasheet table 15). */
#define SX1272_PA_DAC_DEFAULT             0x04
#define SX1272_PA_DAC_20DBM_ON            0x87

/* Lna bits (datasheet table 13). */
#define SX1272_LNA_GAIN_MASK              0xE0
#define SX1272_LNA_BOOST_LF               0x03
#define SX1272_LNA_BOOST_HF               0x0C

/* DetectOptimize values (datasheet table 20). */
#define SX1272_DETECT_OPT_SF6             0x05
#define SX1272_DETECT_OPT_SF7_TO_SF12     0x03

/* InvertIq values (datasheet table 21). */
#define SX1272_INVERT_IQ_NORMAL           0x27
#define SX1272_INVERT_IQ_INVERTED         0x67

/* Sync word default for LoRa (datasheet p. 105). */
#define SX1272_SYNC_WORD_LORA             0x12

/* Driver context (opaque to the user; allocated by caller). */
typedef struct {
    /* LoRa modem configuration */
    uint8_t bandwidth;       /* SX1272_BW_* */
    uint8_t coding_rate;     /* SX1272_CR_* */
    uint8_t spreading_factor; /* SX1272_SF_MIN..SX1272_SF_MAX */
    uint8_t crc_on;          /* 1 = enable payload CRC */
    uint8_t implicit_header; /* 1 = implicit header mode */
    uint16_t preamble_length; /* symbols (RegPreambleMsb/Lsb) */
    uint8_t payload_length;   /* bytes (RegPayloadLength) for implicit mode */

    /* TX power configuration */
    uint8_t pa_select;       /* SX1272_PA_SELECT_* */
    uint8_t max_power;       /* 0..7 (RegPaConfig[6:4]) */
    uint8_t output_power;    /* 0..15 (RegPaConfig[3:0]) */

    /* Frequency (Hz) */
    uint32_t frequency;      /* RF center frequency in Hz */

    /* Internal state */
    uint8_t op_mode;         /* current SX1272_MODE_* */
    uint8_t fifo_tx_base;    /* RegFifoTxBaseAddr */
    uint8_t fifo_rx_base;    /* RegFifoRxBaseAddr */
} sx1272_dev_t;

/* Received packet metadata. */
typedef struct {
    uint8_t *data;           /* pointer to payload (caller-allocated buffer) */
    uint8_t len;             /* payload length in bytes */
    int8_t  rssi;            /* packet RSSI (dBm, from RegPktRssiValue) */
    int8_t  snr;             /* packet SNR (dB, from RegPktSnrValue * 0.25) */
} sx1272_rx_t;

/* Initialize the driver: reset, check RegVersion==0x22, enter sleep, set LoRa mode (LongRangeMode=1 in sleep).
 * Returns SX1272_OK on success. */
int sx1272_init(sx1272_dev_t *dev);

/* Soft reset via RegOpMode (write 0x80 to trigger POR, then wait 5 ms). */
int sx1272_soft_reset(sx1272_dev_t *dev);

/* Set RF center frequency (Hz). Computes Frf = freq * 2^19 / 32,000,000 into RegFrfMsb/Mid/Lsb (0x06-0x08).
 * Must be in sleep or standby mode. */
int sx1272_set_frequency(sx1272_dev_t *dev, uint32_t freq_hz);

/* Configure LoRa modem: bandwidth, coding rate, spreading factor, CRC, implicit header, preamble, payload length.
 * Writes RegModemConfig1 (0x1D), RegModemConfig2 (0x1E), RegModemConfig3 (0x26), RegPreambleMsb/Lsb (0x20/0x21),
 * RegPayloadLength (0x22), RegDetectOptimize (0x31), RegDetectionThreshold (0x37). */
int sx1272_set_modem(sx1272_dev_t *dev,
                     uint8_t bandwidth, uint8_t coding_rate, uint8_t spreading_factor,
                     uint8_t crc_on, uint8_t implicit_header,
                     uint16_t preamble_length, uint8_t payload_length);

/* Set TX power: pa_select (RFO/PABOOST), max_power (0..7), output_power (0..15).
 * Writes RegPaConfig (0x09), RegPaDac (0x4D) if PABOOST. */
int sx1272_set_tx_power(sx1272_dev_t *dev,
                        uint8_t pa_select, uint8_t max_power, uint8_t output_power);

/* Set LNA gain: writes RegLna (0x0C). gain: 0=max, 1..6 steps down, 7=auto (AGC). */
int sx1272_set_lna(sx1272_dev_t *dev, uint8_t gain);

/* Set operating mode (sleep/standby/tx/rx continuous). Blocks until mode change acknowledged. */
int sx1272_set_mode(sx1272_dev_t *dev, uint8_t mode);

/* Transmit a packet: write payload to FIFO (RegFifo=0x00), set payload length, enter TX mode,
 * poll RegIrqFlags for TxDone, clear IRQ flags. Returns SX1272_OK on success. */
int sx1272_tx(sx1272_dev_t *dev, const uint8_t *data, uint8_t len);

/* Receive a packet (continuous mode): poll RegIrqFlags for RxDone or CRC error,
 * read RegFifoRxCurrentAddr (0x25), RegRxNbBytes (0x13), read payload from FIFO,
 * read packet RSSI (RegPktRssiValue 0x1A) and SNR (RegPktSnrValue 0x19).
 * On CRC error returns SX1272_E_CRC and does NOT advance FIFO.
 * Caller must provide buffer of at least 255 bytes in rx->data. */
int sx1272_rx(sx1272_dev_t *dev, sx1272_rx_t *rx);

/* Read current RSSI (RegRssiValue 0x1B, dBm = -157 + value). */
int8_t sx1272_read_rssi(sx1272_dev_t *dev);

/* Read RegIrqFlags (0x12), returns raw flags byte. */
uint8_t sx1272_read_irq(sx1272_dev_t *dev);

/* Clear specific IRQ flags (write 1 to clear). */
int sx1272_clear_irq(sx1272_dev_t *dev, uint8_t flags);

#endif