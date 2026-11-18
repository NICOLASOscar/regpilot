/* Register-level SX1272 SPI simulator implementing the SPI half of hal.h (LoRa register page only).
 * Register map and reset values follow Semtech SX1272/73 datasheet rev. 4, table 39 and table 41
 * (p. 90-113). Registers are the single source of truth: tests read/write mock_sx1272.regs[]. */
#ifndef REGPILOT_MOCK_SX1272_H
#define REGPILOT_MOCK_SX1272_H

#include "mock_bus.h"
#include "sx1272.h"

/* FIFO size (datasheet: 256 bytes). */
#define SX1272_FIFO_SIZE 256U

/* Simulated chip state. */
typedef struct {
    uint8_t regs[256];          /* full register file (LoRa page) */
    uint8_t fifo[SX1272_FIFO_SIZE];
    int ro_violations;          /* writes to read-only registers (ignored) */
    int tx_done_auto;           /* 1: a TX completes the first time RegIrqFlags is read */
    int bus_error;              /* 1: every hal_spi_* call fails with -1 and has no effect */
    int tx_pending;             /* TX started, TxDone not yet raised */
    int rx_pending;             /* a packet was injected and has not arrived yet */
    int rx_crc_error;           /* the pending packet has a bad payload CRC */
    uint8_t rx_data[SX1272_FIFO_SIZE];
    uint8_t rx_len;
    uint8_t rx_rssi_raw;        /* RegPktRssiValue to present */
    int8_t  rx_snr_raw;         /* RegPktSnrValue to present (dB * 4, two's complement) */
} mock_sx1272_t;

extern mock_sx1272_t mock_sx1272;

/* Reset the simulated chip to power-on state: FSK mode, Standby (RegOpMode = 0x01), LoRa register
 * reset values from table 41. Also clears the transaction log and the delay counter. */
void mock_sx1272_reset(void);

/* Set chip version (for testing chip ID check). */
void mock_sx1272_set_version(uint8_t version);

/* Make the chip fail every SPI transfer (hal_spi_read/write return -1, nothing is logged). */
void mock_sx1272_set_bus_error(int enable);

/* Test helper: queue a packet that "arrives" the next time RegIrqFlags is read while the chip is in
 * RX_CONT or RX_SINGLE. rssi_dbm and snr_db are real-world values; the mock stores RAW register values
 * consistent with the datasheet (p. 110-111):
 *   RegPktSnrValue  = snr_db * 4 (two's complement)
 *   RegPktRssiValue = rssi_dbm + 139                 (SNR >= 0)
 *                   = rssi_dbm + 139 - snr_db        (SNR < 0, formula adds PacketSnr * 0.25)
 * e.g. rssi -40 dBm with SNR 10 dB gives raw RSSI 99 and raw SNR 40.
 * On arrival: payload copied to FIFO at FifoRxBaseAddr, RegFifoRxCurrentAddr = FifoRxBaseAddr,
 * RegRxNbBytes = len, RegFifoRxByteAddr = base + len, RxDone|ValidHeader set, packet counter incremented. */
void mock_sx1272_inject_rx_packet(const uint8_t *data, uint8_t len, int8_t rssi_dbm, int8_t snr_db);

/* Same, but the payload CRC is bad: RxDone|ValidHeader|PayloadCrcError are set and the
 * packet counter is not incremented (the payload still lands in the FIFO). */
void mock_sx1272_inject_rx_packet_bad_crc(const uint8_t *data, uint8_t len, int8_t rssi_dbm, int8_t snr_db);

/* Set the "current RSSI" register: RegRssiValue = rssi_dbm + 139 (p. 111). */
void mock_sx1272_set_rssi(int8_t rssi_dbm);

/* Enable/disable automatic TX completion (TxDone + return to Standby, p. 33). */
void mock_sx1272_set_auto_tx_done(int enable);

/* Get count of read-only register write violations. */
int mock_sx1272_ro_violations(void);

#endif
