/* Register-level SX1272 SPI simulator implementing the SPI half of hal.h.
 * Register map and reset values follow Semtech SX1272 datasheet rev. 4,
 * section 7 (register description) and table 12-19. */
#ifndef REGPILOT_MOCK_SX1272_H
#define REGPILOT_MOCK_SX1272_H

#include "mock_bus.h"
#include "sx1272.h"

/* FIFO size (datasheet: 256 bytes). */
#define SX1272_FIFO_SIZE 256U

/* Alias register addresses from public spec header for mock implementation. */
#define REG_FIFO                   SX1272_REG_FIFO
#define REG_OP_MODE                SX1272_REG_OP_MODE
#define REG_FR_MSB                 SX1272_REG_FR_MSB
#define REG_FR_MID                 SX1272_REG_FR_MID
#define REG_FR_LSB                 SX1272_REG_FR_LSB
#define REG_PA_CONFIG              SX1272_REG_PA_CONFIG
#define REG_PA_RAMP                SX1272_REG_PA_RAMP
#define REG_OCP                    SX1272_REG_OCP
#define REG_LNA                    SX1272_REG_LNA
#define REG_FIFO_ADDR_PTR          SX1272_REG_FIFO_ADDR_PTR
#define REG_FIFO_TX_BASE_ADDR      SX1272_REG_FIFO_TX_BASE_ADDR
#define REG_FIFO_RX_BASE_ADDR      SX1272_REG_FIFO_RX_BASE_ADDR
#define REG_IRQ_FLAGS_MASK         SX1272_REG_IRQ_FLAGS_MASK
#define REG_IRQ_FLAGS              SX1272_REG_IRQ_FLAGS
#define REG_RX_NB_BYTES            SX1272_REG_RX_NB_BYTES
#define REG_RX_HEADER_CNT_MSB      SX1272_REG_RX_HEADER_CNT_MSB
#define REG_RX_HEADER_CNT_LSB      SX1272_REG_RX_HEADER_CNT_LSB
#define REG_RX_PACKET_CNT_MSB      SX1272_REG_RX_PACKET_CNT_MSB
#define REG_RX_PACKET_CNT_LSB      SX1272_REG_RX_PACKET_CNT_LSB
#define REG_MODEM_STAT             SX1272_REG_MODEM_STAT
#define REG_PKT_SNR_VALUE          SX1272_REG_PKT_SNR_VALUE
#define REG_PKT_RSSI_VALUE         SX1272_REG_PKT_RSSI_VALUE
#define REG_RSSI_VALUE             SX1272_REG_RSSI_VALUE
#define REG_HOP_CHANNEL            SX1272_REG_HOP_CHANNEL
#define REG_MODEM_CONFIG1          SX1272_REG_MODEM_CONFIG1
#define REG_MODEM_CONFIG2          SX1272_REG_MODEM_CONFIG2
#define REG_SYMB_TIMEOUT_LSB       SX1272_REG_SYMB_TIMEOUT_LSB
#define REG_PREAMBLE_MSB           SX1272_REG_PREAMBLE_MSB
#define REG_PREAMBLE_LSB           SX1272_REG_PREAMBLE_LSB
#define REG_PAYLOAD_LENGTH         SX1272_REG_PAYLOAD_LENGTH
#define REG_MAX_PAYLOAD_LENGTH     SX1272_REG_MAX_PAYLOAD_LENGTH
#define REG_HOP_PERIOD             SX1272_REG_HOP_PERIOD
#define REG_FIFO_RX_BYTE_ADDR      SX1272_REG_FIFO_RX_BYTE_ADDR
#define REG_MODEM_CONFIG3          SX1272_REG_MODEM_CONFIG3
#define REG_FEI_MSB                SX1272_REG_FEI_MSB
#define REG_FEI_MID                SX1272_REG_FEI_MID
#define REG_FEI_LSB                SX1272_REG_FEI_LSB
#define REG_DETECT_OPTIMIZE        SX1272_REG_DETECT_OPTIMIZE
#define REG_INVERT_IQ              SX1272_REG_INVERT_IQ
#define REG_DETECTION_THRESHOLD    SX1272_REG_DETECTION_THRESHOLD
#define REG_SYNC_WORD              SX1272_REG_SYNC_WORD
#define REG_DIO_MAPPING1           SX1272_REG_DIO_MAPPING1
#define REG_DIO_MAPPING2           SX1272_REG_DIO_MAPPING2
#define REG_VERSION                SX1272_REG_VERSION
#define REG_TCXO                   SX1272_REG_TCXO
#define REG_PA_DAC                 SX1272_REG_PA_DAC
#define REG_FORMER_TEMP            SX1272_REG_FORMER_TEMP
#define REG_BIT_RATE_FRAC          SX1272_REG_BIT_RATE_FRAC
#define REG_AGC_REF                SX1272_REG_AGC_REF
#define REG_AGC_THRESH1            SX1272_REG_AGC_THRESH1
#define REG_AGC_THRESH2            SX1272_REG_AGC_THRESH2
#define REG_AGC_THRESH3            SX1272_REG_AGC_THRESH3
#define REG_AGC_THRESH4            SX1272_REG_AGC_THRESH4
#define REG_AGC_THRESH5            SX1272_REG_AGC_THRESH5
#define REG_AGC_STEP1              SX1272_REG_AGC_STEP1
#define REG_AGC_STEP2              SX1272_REG_AGC_STEP2
#define REG_AGC_STEP3              SX1272_REG_AGC_STEP3
#define REG_AGC_STEP4              SX1272_REG_AGC_STEP4
#define REG_AGC_STEP5              SX1272_REG_AGC_STEP5
#define REG_PLL                    SX1272_REG_PLL

/* Alias IRQ flags. */
#define IRQ_RX_TIMEOUT             SX1272_IRQ_RX_TIMEOUT
#define IRQ_RX_DONE                SX1272_IRQ_RX_DONE
#define IRQ_PAYLOAD_CRC_ERROR      SX1272_IRQ_CRC_ERROR
#define IRQ_VALID_HEADER           SX1272_IRQ_VALID_HEADER
#define IRQ_TX_DONE                SX1272_IRQ_TX_DONE
#define IRQ_CAD_DONE               SX1272_IRQ_CAD_DONE
#define IRQ_FHSS_CHANGE_CHANNEL    SX1272_IRQ_FHSS_CHANGE
#define IRQ_CAD_DETECTED           SX1272_IRQ_CAD_DETECTED

/* Alias OpMode bits. */
#define OP_MODE_LONG_RANGE_MODE    SX1272_OP_MODE_LONG_RANGE_MODE
#define OP_MODE_ACCESS_SHARED_REG  SX1272_OP_MODE_ACCESS_SHARED_REG
#define OP_MODE_LOW_FREQ_MODE_ON   SX1272_OP_MODE_LOW_FREQ_MODE_ON
#define OP_MODE_MASK               SX1272_OP_MODE_MASK

/* Alias ModemConfig1 bits. */
#define MC1_BW_MASK                SX1272_MC1_BW_MASK
#define MC1_CR_MASK                SX1272_MC1_CR_MASK
#define MC1_IMPLICIT_HEADER        SX1272_MC1_IMPLICIT_HEADER

/* Alias ModemConfig2 bits. */
#define MC2_SF_MASK                SX1272_MC2_SF_MASK
#define MC2_TX_CONTINUOUS          SX1272_MC2_TX_CONTINUOUS
#define MC2_RX_PAYLOAD_CRC         SX1272_MC2_RX_PAYLOAD_CRC
#define MC2_SYM_TIMEOUT_MSB        SX1272_MC2_SYM_TIMEOUT_MSB

/* Alias ModemConfig3 bits. */
#define MC3_LOW_DATA_RATE_OPT      SX1272_MC3_LOW_DATA_RATE_OPT
#define MC3_AGC_AUTO_ON            SX1272_MC3_AGC_AUTO_ON

/* Alias PaConfig bits. */
#define PA_CONFIG_PA_SELECT        SX1272_PA_CONFIG_PA_SELECT
#define PA_CONFIG_MAX_POWER_MASK   SX1272_PA_CONFIG_MAX_POWER
#define PA_CONFIG_OUTPUT_POWER_MASK SX1272_PA_CONFIG_OUTPUT_POWER

/* Alias PaDac values. */
#define PA_DAC_DEFAULT             SX1272_PA_DAC_DEFAULT
#define PA_DAC_20DBM_ON            SX1272_PA_DAC_20DBM_ON

/* Alias Lna bits. */
#define LNA_GAIN_MASK              SX1272_LNA_GAIN_MASK
#define LNA_BOOST_LF               SX1272_LNA_BOOST_LF
#define LNA_BOOST_HF               SX1272_LNA_BOOST_HF

/* Alias DetectOptimize values. */
#define DETECT_OPT_SF6             SX1272_DETECT_OPT_SF6
#define DETECT_OPT_SF7_TO_SF12     SX1272_DETECT_OPT_SF7_TO_SF12

/* Alias InvertIq values. */
#define INVERT_IQ_NORMAL           SX1272_INVERT_IQ_NORMAL
#define INVERT_IQ_INVERTED         SX1272_INVERT_IQ_INVERTED

/* Alias chip version. */
#define SX1272_CHIP_VERSION        0x22

/* Alias sync word. */
#define SYNC_WORD_LORA             SX1272_SYNC_WORD_LORA

/* Simulated chip state. */
typedef struct {
    uint8_t regs[256];         /* full register file */
    uint8_t fifo[SX1272_FIFO_SIZE];
    uint16_t fifo_tx_base;      /* RegFifoTxBaseAddr */
    uint16_t fifo_rx_base;      /* RegFifoRxBaseAddr */
    uint16_t fifo_addr_ptr;     /* RegFifoAddrPtr */
    uint8_t irq_flags;         /* RegIrqFlags */
    uint8_t irq_mask;          /* RegIrqFlagsMask */
    uint8_t op_mode;           /* RegOpMode (cached for mode transitions) */
    uint8_t frf_msb;           /* RegFrMsb */
    uint8_t frf_mid;           /* RegFrMid */
    uint8_t frf_lsb;           /* RegFrLsb */
    uint8_t modem_config1;     /* RegModemConfig1 */
    uint8_t modem_config2;     /* RegModemConfig2 */
    uint8_t modem_config3;     /* RegModemConfig3 */
    uint8_t payload_len;       /* RegPayloadLength */
    uint8_t rx_nb_bytes;       /* RegRxNbBytes */
    uint8_t rx_header_cnt_msb; /* RegRxHeaderCntMsb */
    uint8_t rx_header_cnt_lsb; /* RegRxHeaderCntLsb */
    uint8_t rx_packet_cnt_msb; /* RegRxPacketCntMsb */
    uint8_t rx_packet_cnt_lsb; /* RegRxPacketCntLsb */
    int8_t  pkt_rssi;          /* RegPktRssiValue */
    int8_t  pkt_snr;           /* RegPktSnrValue (signed, 0.25 dB steps) */
    int8_t  rssi_value;        /* RegRssiValue */
    uint8_t modem_stat;        /* RegModemStat */
    uint8_t detect_optimize;   /* RegDetectOptimize */
    uint8_t detection_threshold; /* RegDetectionThreshold */
    uint8_t invert_iq;         /* RegInvertIQ */
    uint8_t sync_word;         /* RegSyncWord */
    uint8_t dio_mapping1;      /* RegDioMapping1 */
    uint8_t dio_mapping2;      /* RegDioMapping2 */
    uint8_t version;           /* RegVersion */
    uint8_t tcxo;              /* RegTcxo */
    uint8_t pa_dac;            /* RegPaDac */
    uint8_t pa_ramp;           /* RegPaRamp */
    uint8_t ocp;               /* RegOcp */
    uint8_t lna;               /* RegLna */
    uint16_t preamble_len;     /* RegPreambleMsb/Lsb combined */
    uint8_t max_payload_len;   /* RegMaxPayloadLength */
    uint8_t hop_period;        /* RegHopPeriod */
    uint8_t symb_timeout;      /* RegSymbTimeoutLsb */
    uint8_t fei_msb;           /* RegFeiMsb */
    uint8_t fei_mid;           /* RegFeiMid */
    uint8_t fei_lsb;           /* RegFeiLsb */
    int mock_ro_violations;    /* writes to read-only registers */
    int mock_tx_done_auto;     /* auto-set TxDone when entering TX mode */
    int mock_rx_packet_ready;  /* test helper: inject a received packet */
    uint8_t rx_packet_data[SX1272_FIFO_SIZE];
    uint8_t rx_packet_len;
    int8_t  rx_packet_rssi;
    int8_t  rx_packet_snr;
} mock_sx1272_t;

extern mock_sx1272_t mock_sx1272;

/* Reset the simulated chip to power-on defaults. */
void mock_sx1272_reset(void);

/* Set chip version (for testing chip ID check). */
void mock_sx1272_set_version(uint8_t version);

/* Test helper: inject a packet that will be "received" on next RxDone.
 * Copies data into internal buffer; next call to hal_spi_read that triggers
 * RxDone will populate FIFO and registers from this buffer. */
void mock_sx1272_inject_rx_packet(const uint8_t *data, uint8_t len, int8_t rssi, int8_t snr);

/* Enable/disable automatic TxDone when mode changes to TX. */
void mock_sx1272_set_auto_tx_done(int enable);

/* Get count of read-only register write violations. */
int mock_sx1272_ro_violations(void);

#endif