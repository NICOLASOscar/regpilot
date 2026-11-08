/* BME280 driver API contract (written by humans; the agent implements bme280.c).
 * Bus access must go through hal.h. Datasheet: Bosch BME280 rev. 1.24. */
#ifndef BME280_H
#define BME280_H

#include <stdint.h>

#include "hal.h"

#define BME280_OK          0
#define BME280_E_BUS      -1  /* a HAL call failed */
#define BME280_E_CHIP_ID  -2  /* chip id register does not hold the BME280 id */
#define BME280_E_PARAM    -3  /* NULL pointer or out-of-range argument */

/* Oversampling codes (osrs_x fields) and modes as encoded in the registers. */
#define BME280_OSRS_SKIP 0
#define BME280_OSRS_X1   1
#define BME280_OSRS_X2   2
#define BME280_OSRS_X4   3
#define BME280_OSRS_X8   4
#define BME280_OSRS_X16  5
#define BME280_MODE_SLEEP  0
#define BME280_MODE_FORCED 1
#define BME280_MODE_NORMAL 3

typedef struct {
    uint16_t dig_T1; int16_t dig_T2, dig_T3;
    uint16_t dig_P1; int16_t dig_P2, dig_P3, dig_P4, dig_P5, dig_P6, dig_P7, dig_P8, dig_P9;
    uint8_t dig_H1; int16_t dig_H2; uint8_t dig_H3; int16_t dig_H4, dig_H5; int8_t dig_H6;
} bme280_calib_t;

typedef struct {
    uint8_t i2c_addr;      /* 0x76 or 0x77 */
    bme280_calib_t calib;
    int32_t t_fine;        /* shared by the compensation formulas */
} bme280_dev_t;

typedef struct {
    int32_t temperature;   /* 0.01 degC (5123 = 51.23 degC) */
    uint32_t pressure;     /* Pa in Q24.8 (value / 256 = Pa) */
    uint32_t humidity;     /* %RH in Q22.10 (value / 1024 = %RH) */
} bme280_data_t;

/* Store the address, check the chip id, read all calibration words. */
int bme280_init(bme280_dev_t *dev, uint8_t i2c_addr);
/* Soft reset via the reset register, then wait for the device to be ready. */
int bme280_soft_reset(bme280_dev_t *dev);
/* Program humidity/temperature/pressure oversampling and the mode.
 * osrs_* in 0..5, mode in {0,1,3}; anything else -> BME280_E_PARAM without bus access. */
int bme280_set_config(bme280_dev_t *dev, uint8_t osrs_t, uint8_t osrs_p, uint8_t osrs_h, uint8_t mode);
/* Read the raw data registers and return compensated values (integer formulas,
 * 64-bit pressure variant, from the datasheet). */
int bme280_read(bme280_dev_t *dev, bme280_data_t *out);

#endif
