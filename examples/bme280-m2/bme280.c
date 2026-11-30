#include "bme280.h"

static int wr(uint8_t addr, uint8_t reg, uint8_t v) { return hal_i2c_write(addr, reg, &v, 1); }
static int rd(uint8_t addr, uint8_t reg, uint8_t *v) { return hal_i2c_read(addr, reg, v, 1); }

int bme280_init(bme280_dev_t *dev, uint8_t i2c_addr) {
    if (!dev) return BME280_E_PARAM;
    dev->i2c_addr = i2c_addr;

    uint8_t id;
    if (rd(dev->i2c_addr, 0xD0, &id) != 0) return BME280_E_BUS;
    if (id != 0x60) return BME280_E_CHIP_ID;

    uint8_t buf1[26];
    uint8_t buf2[7];

    if (hal_i2c_read(dev->i2c_addr, 0x88, buf1, 26) != 0) return BME280_E_BUS;
    if (hal_i2c_read(dev->i2c_addr, 0xE1, buf2, 7) != 0) return BME280_E_BUS;

    dev->calib.dig_T1 = (uint16_t)((buf1[1] << 8) | buf1[0]);
    dev->calib.dig_T2 = (int16_t)((buf1[3] << 8) | buf1[2]);
    dev->calib.dig_T3 = (int16_t)((buf1[5] << 8) | buf1[4]);

    dev->calib.dig_P1 = (uint16_t)((buf1[7] << 8) | buf1[6]);
    dev->calib.dig_P2 = (int16_t)((buf1[9] << 8) | buf1[8]);
    dev->calib.dig_P3 = (int16_t)((buf1[11] << 8) | buf1[10]);
    dev->calib.dig_P4 = (int16_t)((buf1[13] << 8) | buf1[12]);
    dev->calib.dig_P5 = (int16_t)((buf1[15] << 8) | buf1[14]);
    dev->calib.dig_P6 = (int16_t)((buf1[17] << 8) | buf1[16]);
    dev->calib.dig_P7 = (int16_t)((buf1[19] << 8) | buf1[18]);
    dev->calib.dig_P8 = (int16_t)((buf1[21] << 8) | buf1[20]);
    dev->calib.dig_P9 = (int16_t)((buf1[23] << 8) | buf1[22]);

    dev->calib.dig_H1 = buf1[25];
    dev->calib.dig_H2 = (int16_t)((buf2[1] << 8) | buf2[0]);
    dev->calib.dig_H3 = buf2[2];
    dev->calib.dig_H4 = (int16_t)(((int8_t)buf2[3]) * 16) | (buf2[4] & 0xF);
    dev->calib.dig_H5 = (int16_t)(((int8_t)buf2[5]) * 16) | ((buf2[4] >> 4) & 0xF);
    dev->calib.dig_H6 = buf2[6];

    return BME280_OK;
}

int bme280_set_config(bme280_dev_t *dev, uint8_t osrs_t, uint8_t osrs_p, uint8_t osrs_h, uint8_t mode) {
    if (!dev || osrs_t > 5 || osrs_p > 5 || osrs_h > 5 || mode != 0 && mode != 1 && mode != 3) {
        return BME280_E_PARAM;
    }

    uint8_t ctrl_hum = 0;
    ctrl_hum |= (osrs_h & 0x07);

    if (wr(dev->i2c_addr, 0xF2, ctrl_hum) != 0) return BME280_E_BUS;

    uint8_t ctrl_meas = 0;
    ctrl_meas |= (osrs_t & 0x07) << 5;
    ctrl_meas |= (osrs_p & 0x07) << 2;
    ctrl_meas |= (mode & 0x03);

    if (wr(dev->i2c_addr, 0xF4, ctrl_meas) != 0) return BME280_E_BUS;

    return BME280_OK;
}

int bme280_soft_reset(bme280_dev_t *dev) {
    if (!dev) return BME280_E_PARAM;
    if (wr(dev->i2c_addr, 0xE0, 0xB6) != 0) return BME280_E_BUS;
    hal_delay_ms(10);
    return BME280_OK;
}

int bme280_read(bme280_dev_t *dev, bme280_data_t *out) {
    if (!dev || !out) return BME280_E_PARAM;

    uint8_t buf[8];
    if (hal_i2c_read(dev->i2c_addr, 0xF7, buf, 8) != 0) {
        return BME280_E_BUS;
    }

    int32_t adc_T, adc_P, adc_H;
    adc_T = ((int32_t)buf[3] << 12) | ((int32_t)buf[4] << 4) | (int32_t)(buf[5] >> 4);
    adc_P = ((int32_t)buf[0] << 12) | ((int32_t)buf[1] << 4) | (int32_t)(buf[2] >> 4);
    adc_H = ((int32_t)buf[6] << 8) | (int32_t)buf[7];

    int32_t var1, var2, T;
    var1 = ((((adc_T >> 3) - ((int32_t)dev->calib.dig_T1 << 1))) * ((int32_t)dev->calib.dig_T2)) >> 11;
    var2 = (((((adc_T >> 4) - ((int32_t)dev->calib.dig_T1)) * ((adc_T >> 4) - ((int32_t)dev->calib.dig_T1))) >> 12) * ((int32_t)dev->calib.dig_T3)) >> 14;
    dev->t_fine = var1 + var2;
    T = (dev->t_fine * 5 + 128) >> 8;
    out->temperature = T;

    int64_t var1_p, var2_p, p;
    var1_p = ((int64_t)dev->t_fine) - 128000;
    var2_p = var1_p * var1_p * (int64_t)dev->calib.dig_P6;
    var2_p = var2_p + ((var1_p * (int64_t)dev->calib.dig_P5) << 17);
    var2_p = var2_p + (((int64_t)dev->calib.dig_P4) << 35);
    var1_p = ((var1_p * var1_p * (int64_t)dev->calib.dig_P3) >> 8) + ((var1_p * (int64_t)dev->calib.dig_P2) << 12);
    var1_p = (((((int64_t)1) << 47) + var1_p)) * ((int64_t)dev->calib.dig_P1) >> 33;
    if (var1_p == 0) {
        out->pressure = 0;
    } else {
        p = 1048576 - adc_P;
        p = (((p << 31) - var2_p) * 3125) / var1_p;
        int64_t var1_h, var2_h;
        var1_h = (((int64_t)dev->calib.dig_P9) * (p >> 13) * (p >> 13)) >> 25;
        var2_h = (((int64_t)dev->calib.dig_P8) * p) >> 19;
        p = ((p + var1_h + var2_h) >> 8) + (((int64_t)dev->calib.dig_P7) << 4);
        out->pressure = (uint32_t)p;
    }

    int32_t v_x1_u32r;
    v_x1_u32r = (dev->t_fine - ((int32_t)76800));
    v_x1_u32r = (((((adc_H << 14) - (((int32_t)dev->calib.dig_H4) << 20) - (((int32_t)dev->calib.dig_H5) * v_x1_u32r)) + ((int32_t)16384)) >> 15) * (((((((v_x1_u32r * ((int32_t)dev->calib.dig_H6)) >> 10) * (((v_x1_u32r * ((int32_t)dev->calib.dig_H3)) >> 11) + ((int32_t)32768))) >> 10) + ((int32_t)2097152)) * ((int32_t)dev->calib.dig_H2) + 8192) >> 14));
    v_x1_u32r = (v_x1_u32r - (((((v_x1_u32r >> 15) * (v_x1_u32r >> 15)) >> 7) * ((int32_t)dev->calib.dig_H1)) >> 4));
    v_x1_u32r = (v_x1_u32r < 0 ? 0 : v_x1_u32r);
    v_x1_u32r = (v_x1_u32r > 419430400 ? 419430400 : v_x1_u32r);
    out->humidity = (uint32_t)(v_x1_u32r >> 12);

    return BME280_OK;
}
