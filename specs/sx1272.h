/* SX1272 driver API contract (written by humans; the agent implements sx1272.c).
 * Bus access must go through hal.h. Datasheet: Semtech SX1272/73 rev. 4, March 2013
 * ("p. N" below = datasheet page number). LoRa mode only; FSK/OOK not supported.
 * NOTE: this chip is NOT an SX1276: it covers 860-1020 MHz only, has no LowFrequencyMode
 * bit, no RegModemConfig3, no MaxPower field in RegPaConfig, and RegPaDac is at 0x5A. */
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

/* RF frequency band (p. 1, p. 11: 860 - 1020 MHz). Frf = freq_hz * 2^19 / 32 MHz (p. 108). */
#define SX1272_FREQ_MIN_HZ  860000000UL
#define SX1272_FREQ_MAX_HZ  1020000000UL

/* LoRa bandwidth encodings (RegModemConfig1[7:6] "Bw", p. 111; 11 = reserved). */
#define SX1272_BW_125KHZ    0
#define SX1272_BW_250KHZ    1
#define SX1272_BW_500KHZ    2

/* LoRa coding rate encodings (RegModemConfig1[5:3] "CodingRate", p. 111). */
#define SX1272_CR_4_5       1
#define SX1272_CR_4_6       2
#define SX1272_CR_4_7       3
#define SX1272_CR_4_8       4

/* Spreading factor (RegModemConfig2[7:4], p. 112): 6..12. SF6 requires implicit header (p. 28). */
#define SX1272_SF_MIN       6
#define SX1272_SF_MAX       12

/* Minimum value of RegPreambleMsb/Lsb (p. 27: 6 to 65535). */
#define SX1272_PREAMBLE_MIN 6

/* OpMode values (RegOpMode[2:0], p. 107). */
#define SX1272_MODE_SLEEP       0
#define SX1272_MODE_STANDBY     1
#define SX1272_MODE_FSTX        2
#define SX1272_MODE_TX          3
#define SX1272_MODE_FSRX        4
#define SX1272_MODE_RX_CONT     5
#define SX1272_MODE_RX_CONTINUOUS SX1272_MODE_RX_CONT   /* alias of RX_CONT */
#define SX1272_MODE_RX_SINGLE   6
#define SX1272_MODE_CAD         7

/* RegPaConfig PaSelect bit 7 (p. 108): 0 = RFIO pin (max 13 dBm), 1 = PA_BOOST pin (max 20 dBm). */
#define SX1272_PA_SELECT_RFO    0
#define SX1272_PA_SELECT_PABOOST 1

/* LNA gain steps for sx1272_set_lna (RegLna LnaGain 001..110 = G1..G6, p. 109). */
#define SX1272_LNA_GAIN_AUTO    0   /* AGC loop controls the gain (RegModemConfig2 AgcAutoOn=1) */
#define SX1272_LNA_GAIN_G1      1   /* maximum gain */
#define SX1272_LNA_GAIN_G6      6   /* minimum gain */

/* IRQ flags (RegIrqFlags, p. 110). Writing 1 to a flag clears it. */
#define SX1272_IRQ_RX_TIMEOUT   0x80
#define SX1272_IRQ_RX_DONE      0x40
#define SX1272_IRQ_CRC_ERROR    0x20
#define SX1272_IRQ_VALID_HEADER 0x10
#define SX1272_IRQ_TX_DONE      0x08
#define SX1272_IRQ_CAD_DONE     0x04
#define SX1272_IRQ_FHSS_CHANGE  0x02
#define SX1272_IRQ_CAD_DETECTED 0x01

/* Register addresses, LoRa mode (datasheet table 41, p. 107-113). */
#define SX1272_REG_FIFO                   0x00
#define SX1272_REG_OP_MODE                0x01
#define SX1272_REG_FR_MSB                 0x06
#define SX1272_REG_FR_MID                 0x07
#define SX1272_REG_FR_LSB                 0x08
#define SX1272_REG_PA_CONFIG              0x09
#define SX1272_REG_PA_RAMP                0x0A
#define SX1272_REG_OCP                    0x0B
#define SX1272_REG_LNA                    0x0C
#define SX1272_REG_FIFO_ADDR_PTR          0x0D
#define SX1272_REG_FIFO_TX_BASE_ADDR      0x0E
#define SX1272_REG_FIFO_RX_BASE_ADDR      0x0F
#define SX1272_REG_FIFO_RX_CURRENT_ADDR   0x10  /* start address of the last packet received */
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
#define SX1272_REG_FEI_MSB                0x28
#define SX1272_REG_FEI_MID                0x29
#define SX1272_REG_FEI_LSB                0x2A
#define SX1272_REG_DETECT_OPTIMIZE        0x31
#define SX1272_REG_INVERT_IQ              0x33
#define SX1272_REG_DETECTION_THRESHOLD    0x37
#define SX1272_REG_SYNC_WORD              0x39
#define SX1272_REG_DIO_MAPPING1           0x40
#define SX1272_REG_DIO_MAPPING2           0x41
#define SX1272_REG_VERSION                0x42
#define SX1272_REG_PA_DAC                 0x5A
/* There is no RegModemConfig3 on the SX1272: 0x26 is reserved. */

#define SX1272_CHIP_VERSION               0x22  /* RegVersion reset value (p. 92) */

/* RegOpMode bits (p. 107). Bits 5:3 are unused. LongRangeMode can only be changed in Sleep mode. */
#define SX1272_OP_MODE_LONG_RANGE_MODE    0x80  /* bit 7: 1 = LoRa, 0 = FSK/OOK */
#define SX1272_OP_MODE_ACCESS_SHARED_REG  0x40  /* bit 6 */
#define SX1272_OP_MODE_MASK               0x07  /* bits 2:0 = mode */

/* RegModemConfig1 (0x1D) bits (p. 111). */
#define SX1272_MC1_BW_MASK                0xC0  /* bits 7:6 */
#define SX1272_MC1_BW_SHIFT               6
#define SX1272_MC1_CR_MASK                0x38  /* bits 5:3 */
#define SX1272_MC1_CR_SHIFT               3
#define SX1272_MC1_IMPLICIT_HEADER        0x04  /* bit 2 ImplicitHeaderModeOn */
#define SX1272_MC1_RX_PAYLOAD_CRC         0x02  /* bit 1 RxPayloadCrcOn */
#define SX1272_MC1_LOW_DATA_RATE_OPT      0x01  /* bit 0 LowDataRateOptimize: mandated for SF11/SF12 at 125 kHz */

/* RegModemConfig2 (0x1E) bits (p. 112). */
#define SX1272_MC2_SF_MASK                0xF0  /* bits 7:4 */
#define SX1272_MC2_SF_SHIFT               4
#define SX1272_MC2_TX_CONTINUOUS          0x08  /* bit 3 TxContinuousMode */
#define SX1272_MC2_AGC_AUTO_ON            0x04  /* bit 2 AgcAutoOn (reset value 1) */
#define SX1272_MC2_SYM_TIMEOUT_MSB        0x03  /* bits 1:0 SymbTimeout(9:8) */

/* RegPaConfig (0x09) bits (p. 108): bit 7 PaSelect, bits 6:4 unused, bits 3:0 OutputPower.
 * Pout = 2 + OutputPower dBm on PA_BOOST, -1 + OutputPower dBm on RFIO. */
#define SX1272_PA_CONFIG_PA_SELECT        0x80
#define SX1272_PA_CONFIG_OUTPUT_POWER     0x0F

/* RegPaDac (0x5A) values (p. 106): bits 7:3 are reserved and must keep 0x10 (0x80),
 * PaDac[2:0] = 0x04 default, 0x07 = +20 dBm on PA_BOOST when OutputPower = 1111. */
#define SX1272_PA_DAC_DEFAULT             0x84
#define SX1272_PA_DAC_20DBM_ON            0x87

/* RegLna (0x0C) bits (p. 109): LnaGain[7:5], bits 4:2 reserved, LnaBoost[1:0]. */
#define SX1272_LNA_GAIN_MASK              0xE0
#define SX1272_LNA_GAIN_SHIFT             5
#define SX1272_LNA_BOOST_MASK             0x03
#define SX1272_LNA_BOOST_ON               0x03  /* 11 = boost on (150% LNA current); 00 = default */

/* RegDetectOptimize (0x31) / RegDetectionThreshold (0x37) (p. 113).
 * Only DetectionOptimize[2:0] of 0x31 is ours; the other bits are reserved/AutomaticIFOn. */
#define SX1272_DETECT_OPT_MASK            0x07
#define SX1272_DETECT_OPT_SF6             0x05
#define SX1272_DETECT_OPT_SF7_TO_SF12     0x03
#define SX1272_DETECT_THRESH_SF6          0x0C
#define SX1272_DETECT_THRESH_SF7_TO_SF12  0x0A

/* LoRa sync word reset value (RegSyncWord 0x39, p. 113). 0x34 is reserved for LoRaWAN. */
#define SX1272_SYNC_WORD_LORA             0x12

/* RSSI offset (p. 111): dBm = SX1272_RSSI_OFFSET + raw. */
#define SX1272_RSSI_OFFSET                (-139)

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
    int8_t  rssi;            /* packet RSSI in dBm (see sx1272_rx), saturated to int8_t */
    int8_t  snr;             /* packet SNR in dB = (int8_t)RegPktSnrValue / 4, truncated toward zero */
} sx1272_rx_t;

/* Initialize the driver: read RegVersion (must be 0x22, else SX1272_E_CHIP_ID), enter Sleep mode,
 * then set LongRangeMode=1 while in Sleep (the bit can only be changed in Sleep, p. 107; LoRa sleep
 * is RegOpMode = 0x80), write RegFifoTxBaseAddr = RegFifoRxBaseAddr = 0 and fill *dev with the
 * chip reset defaults of the LoRa modem (BW 125 kHz, CR 4/5, SF7, CRC off, explicit header, preamble 8,
 * PA_BOOST/OutputPower 15, frequency 915 MHz = reset value Frf 0xE4C000, p. 108).
 * On return the device is in SLEEP (dev->op_mode = SX1272_MODE_SLEEP).
 * Returns SX1272_E_PARAM if dev is NULL, SX1272_E_BUS on a HAL error. */
int sx1272_init(sx1272_dev_t *dev);

/* "Soft reset". The SX1272 has no register-triggered reset (a manual reset needs pin 6, which the HAL
 * does not expose, p. 115). This call brings the modem back to a known state from any mode: write
 * Sleep (RegOpMode = 0x00), then LoRa sleep (0x80), wait at least 5 ms (hal_delay_ms, p. 115)
 * and update dev->op_mode = SLEEP. */
int sx1272_soft_reset(sx1272_dev_t *dev);

/* Set RF center frequency (Hz). Valid range SX1272_FREQ_MIN_HZ..SX1272_FREQ_MAX_HZ inclusive;
 * anything else returns SX1272_E_PARAM without touching the bus.
 * Frf = freq_hz * 2^19 / 32,000,000 (integer, truncated) written to RegFrMsb/Mid/Lsb (0x06-0x08);
 * the chip must be in Sleep or Standby (the driver switches to Standby if it is not). */
int sx1272_set_frequency(sx1272_dev_t *dev, uint32_t freq_hz);

/* Configure LoRa modem: bandwidth (SX1272_BW_*), coding rate (SX1272_CR_*), spreading factor (6..12),
 * payload CRC, implicit header, preamble length (>= 6 symbols) and payload length.
 * Returns SX1272_E_PARAM (no bus access) for: NULL dev, bandwidth > SX1272_BW_500KHZ, coding rate outside 1..4,
 * SF outside 6..12, SF6 with explicit header (p. 28), preamble < 6, implicit header with payload_length 0 (p. 112).
 * Writes:
 *  - RegModemConfig1 (0x1D) = Bw<<6 | CodingRate<<3 | ImplicitHeaderModeOn<<2 | RxPayloadCrcOn<<1 | LowDataRateOptimize,
 *    LowDataRateOptimize = 1 only for SF11/SF12 at 125 kHz (p. 111);
 *  - RegModemConfig2 (0x1E): SpreadingFactor[7:4] only; bits 3:0 (TxContinuousMode, AgcAutoOn, SymbTimeout MSB)
 *    must be preserved (read-modify-write);
 *  - RegPreambleMsb/Lsb (0x20/0x21), RegPayloadLength (0x22);
 *  - RegDetectOptimize (0x31): DetectionOptimize[2:0] = 0x05 for SF6, 0x03 for SF7..SF12, other bits preserved;
 *  - RegDetectionThreshold (0x37) = 0x0C for SF6, 0x0A for SF7..SF12 (p. 113).
 * RegModemConfig3 does not exist on this chip. */
int sx1272_set_modem(sx1272_dev_t *dev,
                     uint8_t bandwidth, uint8_t coding_rate, uint8_t spreading_factor,
                     uint8_t crc_on, uint8_t implicit_header,
                     uint16_t preamble_length, uint8_t payload_length);

/* Set TX power: pa_select (SX1272_PA_SELECT_RFO / _PABOOST) and output_power (0..15), else SX1272_E_PARAM.
 * Writes RegPaConfig (0x09) = pa_select<<7 | output_power (bits 6:4 are unused, write 0) and
 * RegPaDac (0x5A): SX1272_PA_DAC_20DBM_ON (0x87) when pa_select is PA_BOOST and output_power is 15
 * (+20 dBm option, p. 106), otherwise SX1272_PA_DAC_DEFAULT (0x84).
 * Pout = 2 + output_power dBm on PA_BOOST, -1 + output_power dBm on RFO (p. 108). RegPaRamp (0x0A) is not touched. */
int sx1272_set_tx_power(sx1272_dev_t *dev, uint8_t pa_select, uint8_t output_power);

/* Set LNA: gain = SX1272_LNA_GAIN_AUTO (0) selects the internal AGC (RegModemConfig2 AgcAutoOn = 1);
 * gain 1..6 (G1 = max .. G6 = min) clears AgcAutoOn and writes LnaGain = gain to RegLna[7:5].
 * boost: 0 = default LNA current (LnaBoost = 00), 1 = boost on (LnaBoost = 11, RegLna[1:0]).
 * RegLna (0x0C) = LnaGain<<5 | LnaBoost (reserved bits 4:2 = 0; in AGC mode LnaGain is written as G1).
 * RegModemConfig2 is updated read-modify-write: only the AgcAutoOn bit changes.
 * gain > 6 or boost > 1 returns SX1272_E_PARAM without touching the bus. */
int sx1272_set_lna(sx1272_dev_t *dev, uint8_t gain, uint8_t boost);

/* Set operating mode (SX1272_MODE_*, > 7 is SX1272_E_PARAM). Writes RegOpMode preserving the LongRangeMode
 * bit (bits 2:0 = mode) and reads it back until the mode bits match (up to 10 ms), then updates dev->op_mode.
 * Returns SX1272_E_BUS if the mode is not acknowledged. */
int sx1272_set_mode(sx1272_dev_t *dev, uint8_t mode);

/* Transmit a packet. The LoRa FIFO is cleared and not accessible in Sleep (p. 107), so: switch to Standby,
 * set RegFifoAddrPtr (0x0D) = FifoTxBaseAddr, write the payload to RegFifo (0x00), write RegPayloadLength (0x22),
 * enter TX mode, poll RegIrqFlags for TxDone (up to ~1 s, else SX1272_E_BUS), clear TxDone (write 1 to it) and
 * leave the device in Standby (the chip returns to Standby by itself after TX, p. 33).
 * NULL pointers or len == 0 return SX1272_E_PARAM. Returns SX1272_OK on success. */
int sx1272_tx(sx1272_dev_t *dev, const uint8_t *data, uint8_t len);

/* Receive a packet (continuous mode, enters RX_CONT if not already in it): poll RegIrqFlags (0x12) until RxDone
 * or PayloadCrcError is set (about 5 s, else SX1272_E_BUS). A packet with a CRC error sets both RxDone and
 * PayloadCrcError: on PayloadCrcError the driver clears RxDone|PayloadCrcError|ValidHeader, returns SX1272_E_CRC and
 * does NOT touch RegFifoAddrPtr or the FIFO.
 * On success: read RegRxNbBytes (0x13) and RegFifoRxCurrentAddr (0x10, start of the last packet),
 * set RegFifoAddrPtr (0x0D) = RegFifoRxCurrentAddr, read the payload from RegFifo (0x00), read RegPktSnrValue
 * (0x19) and RegPktRssiValue (0x1A), clear RxDone and ValidHeader.
 * rx->snr = (int8_t)RegPktSnrValue / 4 (two's complement, 0.25 dB steps, p. 110);
 * rx->rssi (dBm, p. 111) = -139 + RegPktRssiValue when SNR >= 0, and
 *                           -139 + RegPktRssiValue + RegPktSnrValue * 0.25 when SNR < 0 (saturate to -128).
 * Caller must provide a buffer of at least 255 bytes in rx->data. */
int sx1272_rx(sx1272_dev_t *dev, sx1272_rx_t *rx);

/* Read current RSSI (RegRssiValue 0x1B): dBm = -139 + value (p. 111), saturated to int8_t (-128 .. 116).
 * Returns -128 on NULL dev or bus error. */
int8_t sx1272_read_rssi(sx1272_dev_t *dev);

/* Read RegIrqFlags (0x12), returns raw flags byte (0 on NULL dev or bus error). */
uint8_t sx1272_read_irq(sx1272_dev_t *dev);

/* Clear specific IRQ flags: writes `flags` to RegIrqFlags (write 1 to clear, p. 110); other flags stay set. */
int sx1272_clear_irq(sx1272_dev_t *dev, uint8_t flags);

#endif
