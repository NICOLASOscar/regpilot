/* Register-level BME280 simulator implementing the I2C half of hal.h.
 * Register map and reset values follow the Bosch BME280 datasheet (rev. 1.24),
 * section 5 (memory map) and table 16 (calibration storage). */
#include "mock_bme280.h"

#include <string.h>

#include "../hal.h"

uint8_t mock_bme280_regs[256];
int mock_bme280_ro_violations;
uint8_t mock_bme280_effective_ctrl_hum;
int mock_bme280_soft_resets;
static uint8_t mock_addr = 0x76;

const mock_bme280_calib_t mock_bme280_calib = {
    .T1 = 28485, .T2 = 26735, .T3 = -1000,
    .P1 = 36738, .P2 = -10635, .P3 = 3024, .P4 = 6980, .P5 = -1, .P6 = -7,
    .P7 = 9900, .P8 = -10230, .P9 = 4285,
    .H1 = 75, .H2 = 362, .H3 = 0, .H4 = 313, .H5 = -50, .H6 = -30,
};

static void put16(uint8_t reg, uint16_t v) {
    mock_bme280_regs[reg] = (uint8_t)(v & 0xFF);
    mock_bme280_regs[reg + 1] = (uint8_t)(v >> 8);
}

static void load_calibration(void) {
    const mock_bme280_calib_t *c = &mock_bme280_calib;
    put16(0x88, c->T1); put16(0x8A, (uint16_t)c->T2); put16(0x8C, (uint16_t)c->T3);
    put16(0x8E, c->P1); put16(0x90, (uint16_t)c->P2); put16(0x92, (uint16_t)c->P3);
    put16(0x94, (uint16_t)c->P4); put16(0x96, (uint16_t)c->P5); put16(0x98, (uint16_t)c->P6);
    put16(0x9A, (uint16_t)c->P7); put16(0x9C, (uint16_t)c->P8); put16(0x9E, (uint16_t)c->P9);
    mock_bme280_regs[0xA1] = c->H1;
    put16(0xE1, (uint16_t)c->H2);
    mock_bme280_regs[0xE3] = c->H3;
    /* 0xE4 = H4[11:4], 0xE5[3:0] = H4[3:0], 0xE5[7:4] = H5[3:0], 0xE6 = H5[11:4] */
    uint16_t h4 = (uint16_t)c->H4 & 0x0FFF, h5 = (uint16_t)c->H5 & 0x0FFF;
    mock_bme280_regs[0xE4] = (uint8_t)(h4 >> 4);
    mock_bme280_regs[0xE5] = (uint8_t)((h4 & 0x0F) | ((h5 & 0x0F) << 4));
    mock_bme280_regs[0xE6] = (uint8_t)(h5 >> 4);
    mock_bme280_regs[0xE7] = (uint8_t)c->H6;
}

static void power_on_registers(void) {
    mock_bme280_regs[0xF2] = 0x00; /* ctrl_hum */
    mock_bme280_regs[0xF3] = 0x00; /* status */
    mock_bme280_regs[0xF4] = 0x00; /* ctrl_meas */
    mock_bme280_regs[0xF5] = 0x00; /* config */
    mock_bme280_effective_ctrl_hum = 0;
}

void mock_bme280_reset(uint8_t i2c_addr) {
    memset(mock_bme280_regs, 0, sizeof mock_bme280_regs);
    mock_addr = i2c_addr;
    mock_bme280_regs[0xD0] = 0x60; /* chip id */
    load_calibration();
    power_on_registers();
    mock_bme280_set_raw(0x80000, 0x80000, 0x8000); /* "skipped" values */
    mock_bme280_ro_violations = 0;
    mock_bme280_soft_resets = 0;
    mock_log_clear();
}

void mock_bme280_set_chip_id(uint8_t id) { mock_bme280_regs[0xD0] = id; }

void mock_bme280_set_raw(int32_t t, int32_t p, int32_t h) {
    mock_bme280_regs[0xF7] = (uint8_t)(p >> 12);
    mock_bme280_regs[0xF8] = (uint8_t)(p >> 4);
    mock_bme280_regs[0xF9] = (uint8_t)((p & 0x0F) << 4);
    mock_bme280_regs[0xFA] = (uint8_t)(t >> 12);
    mock_bme280_regs[0xFB] = (uint8_t)(t >> 4);
    mock_bme280_regs[0xFC] = (uint8_t)((t & 0x0F) << 4);
    mock_bme280_regs[0xFD] = (uint8_t)(h >> 8);
    mock_bme280_regs[0xFE] = (uint8_t)(h & 0xFF);
}

static int writable(unsigned reg) { return reg == 0xE0 || reg == 0xF2 || reg == 0xF4 || reg == 0xF5; }

static void record(mock_op_t op, uint8_t reg, const uint8_t *data, size_t len) {
    if (mock_log_len >= MOCK_LOG_MAX) return;
    mock_txn_t *t = &mock_log[mock_log_len++];
    t->op = op; t->reg = reg; t->len = len;
    memcpy(t->data, data, len < sizeof t->data ? len : sizeof t->data);
}

int hal_i2c_write(uint8_t dev_addr, uint8_t reg, const uint8_t *data, size_t len) {
    if (dev_addr != mock_addr || data == NULL || len == 0) return -1; /* NACK */
    record(MOCK_WRITE, reg, data, len);
    for (size_t i = 0; i < len; i++) {
        unsigned r = (unsigned)reg + i;
        if (r > 0xFF || !writable(r)) { mock_bme280_ro_violations++; continue; }
        if (r == 0xE0) {
            if (data[i] == 0xB6) { power_on_registers(); mock_bme280_soft_resets++; }
            continue; /* reset register always reads 0x00 */
        }
        mock_bme280_regs[r] = (r == 0xF2) ? (data[i] & 0x07) : data[i];
        if (r == 0xF4) mock_bme280_effective_ctrl_hum = mock_bme280_regs[0xF2];
    }
    return 0;
}

int hal_i2c_read(uint8_t dev_addr, uint8_t reg, uint8_t *data, size_t len) {
    if (dev_addr != mock_addr || data == NULL || len == 0) return -1;
    for (size_t i = 0; i < len; i++) data[i] = mock_bme280_regs[(uint8_t)(reg + i)];
    record(MOCK_READ, reg, data, len);
    return 0;
}

/* The BME280 mock has no SPI wiring. */
int hal_spi_write(uint8_t reg, const uint8_t *data, size_t len) { (void)reg; (void)data; (void)len; return -1; }
int hal_spi_read(uint8_t reg, uint8_t *data, size_t len) { (void)reg; (void)data; (void)len; return -1; }
