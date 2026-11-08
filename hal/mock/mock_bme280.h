#ifndef REGPILOT_MOCK_BME280_H
#define REGPILOT_MOCK_BME280_H

#include "mock_bus.h"

/* Calibration words used by the mock (realistic values, incl. signed ones). */
typedef struct {
    uint16_t T1; int16_t T2, T3;
    uint16_t P1; int16_t P2, P3, P4, P5, P6, P7, P8, P9;
    uint8_t H1; int16_t H2; uint8_t H3; int16_t H4, H5; int8_t H6;
} mock_bme280_calib_t;

extern uint8_t mock_bme280_regs[256];
extern const mock_bme280_calib_t mock_bme280_calib;

/* Reset the simulated chip (power-on values, given address 0x76 or 0x77). */
void mock_bme280_reset(uint8_t i2c_addr);
void mock_bme280_set_chip_id(uint8_t id);
/* Load raw 20/20/16-bit ADC values into the data registers 0xF7..0xFE. */
void mock_bme280_set_raw(int32_t adc_t, int32_t adc_p, int32_t adc_h);
/* Writes that targeted read-only registers (id, calibration, data, status). */
extern int mock_bme280_ro_violations;
/* ctrl_hum value latched by the last ctrl_meas write (datasheet: ctrl_hum
 * changes only become effective after a write to ctrl_meas). */
extern uint8_t mock_bme280_effective_ctrl_hum;
extern int mock_bme280_soft_resets;

#endif
