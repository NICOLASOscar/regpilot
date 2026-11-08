/* Hand-written acceptance tests for a BME280 driver (never written by the agent).
 * Expected values come from the datasheet's integer compensation code (BME280 rev. 1.24,
 * section 4.2.3), re-implemented here independently from the driver under test. */
#include <stdio.h>
#include <string.h>

#include "bme280.h"
#include "mock_bme280.h"

static int failures, checks;
#define CHECK(cond, ...) do { checks++; if (!(cond)) { failures++; \
    printf("  FAIL %s:%d: ", __func__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

/* ---------- reference compensation (datasheet 4.2.3) ---------- */
static int32_t ref_t_fine;
static int32_t ref_T(int32_t adc_T) {
    const mock_bme280_calib_t *c = &mock_bme280_calib;
    int32_t var1 = ((((adc_T >> 3) - ((int32_t)c->T1 << 1))) * ((int32_t)c->T2)) >> 11;
    int32_t var2 = (((((adc_T >> 4) - ((int32_t)c->T1)) * ((adc_T >> 4) - ((int32_t)c->T1))) >> 12) *
                    ((int32_t)c->T3)) >> 14;
    ref_t_fine = var1 + var2;
    return (ref_t_fine * 5 + 128) >> 8;
}
static uint32_t ref_P(int32_t adc_P) {
    const mock_bme280_calib_t *c = &mock_bme280_calib;
    int64_t var1 = ((int64_t)ref_t_fine) - 128000;
    int64_t var2 = var1 * var1 * (int64_t)c->P6;
    var2 = var2 + ((var1 * (int64_t)c->P5) << 17);
    var2 = var2 + (((int64_t)c->P4) << 35);
    var1 = ((var1 * var1 * (int64_t)c->P3) >> 8) + ((var1 * (int64_t)c->P2) << 12);
    var1 = (((((int64_t)1) << 47) + var1)) * ((int64_t)c->P1) >> 33;
    if (var1 == 0) return 0;
    int64_t p = 1048576 - adc_P;
    p = (((p << 31) - var2) * 3125) / var1;
    var1 = (((int64_t)c->P9) * (p >> 13) * (p >> 13)) >> 25;
    var2 = (((int64_t)c->P8) * p) >> 19;
    p = ((p + var1 + var2) >> 8) + (((int64_t)c->P7) << 4);
    return (uint32_t)p;
}
static uint32_t ref_H(int32_t adc_H) {
    const mock_bme280_calib_t *c = &mock_bme280_calib;
    int32_t v = (ref_t_fine - ((int32_t)76800));
    v = (((((adc_H << 14) - (((int32_t)c->H4) << 20) - (((int32_t)c->H5) * v)) + ((int32_t)16384)) >> 15) *
         (((((((v * ((int32_t)c->H6)) >> 10) * (((v * ((int32_t)c->H3)) >> 11) + ((int32_t)32768))) >> 10) +
            ((int32_t)2097152)) * ((int32_t)c->H2) + 8192) >> 14));
    v = (v - (((((v >> 15) * (v >> 15)) >> 7) * ((int32_t)c->H1)) >> 4));
    v = (v < 0 ? 0 : v);
    v = (v > 419430400 ? 419430400 : v);
    return (uint32_t)(v >> 12);
}

/* ---------- tests ---------- */
static void test_init_ok_and_chip_id(void) {
    bme280_dev_t dev;
    mock_bme280_reset(0x76);
    CHECK(bme280_init(&dev, 0x76) == BME280_OK, "init on a genuine BME280 must return BME280_OK");
    CHECK(dev.i2c_addr == 0x76, "i2c_addr not stored (got 0x%02X)", dev.i2c_addr);

    mock_bme280_reset(0x77);
    CHECK(bme280_init(&dev, 0x77) == BME280_OK, "init must also work at address 0x77");

    mock_bme280_reset(0x76);
    mock_bme280_set_chip_id(0x58); /* BMP280 */
    CHECK(bme280_init(&dev, 0x76) == BME280_E_CHIP_ID, "chip id 0x58 must be rejected with BME280_E_CHIP_ID");
}

static void test_init_bus_error_and_params(void) {
    bme280_dev_t dev;
    mock_bme280_reset(0x76);
    CHECK(bme280_init(&dev, 0x77) == BME280_E_BUS, "no device at 0x77: HAL error must give BME280_E_BUS");
    CHECK(bme280_init(NULL, 0x76) == BME280_E_PARAM, "NULL dev must give BME280_E_PARAM");
}

static void test_calibration_words(void) {
    bme280_dev_t dev;
    const mock_bme280_calib_t *c = &mock_bme280_calib;
    mock_bme280_reset(0x76);
    memset(&dev, 0, sizeof dev);
    if (bme280_init(&dev, 0x76) != BME280_OK) { CHECK(0, "init failed"); return; }
    const bme280_calib_t *k = &dev.calib;
    CHECK(k->dig_T1 == c->T1 && k->dig_T2 == c->T2 && k->dig_T3 == c->T3,
          "dig_T: got %u %d %d, want %u %d %d", k->dig_T1, k->dig_T2, k->dig_T3, c->T1, c->T2, c->T3);
    CHECK(k->dig_P1 == c->P1 && k->dig_P2 == c->P2 && k->dig_P3 == c->P3 && k->dig_P4 == c->P4 &&
          k->dig_P5 == c->P5 && k->dig_P6 == c->P6 && k->dig_P7 == c->P7 && k->dig_P8 == c->P8 &&
          k->dig_P9 == c->P9, "dig_P1..P9 mismatch (P2 got %d want %d, P8 got %d want %d)",
          k->dig_P2, c->P2, k->dig_P8, c->P8);
    CHECK(k->dig_H1 == c->H1, "dig_H1: got %u want %u (register 0xA1)", k->dig_H1, c->H1);
    CHECK(k->dig_H2 == c->H2 && k->dig_H3 == c->H3, "dig_H2/H3: got %d %u want %d %u",
          k->dig_H2, k->dig_H3, c->H2, c->H3);
    CHECK(k->dig_H4 == c->H4, "dig_H4: got %d want %d (0xE4[7:0]<<4 | 0xE5[3:0])", k->dig_H4, c->H4);
    CHECK(k->dig_H5 == c->H5, "dig_H5: got %d want %d (0xE6<<4 | 0xE5[7:4], signed 12-bit)", k->dig_H5, c->H5);
    CHECK(k->dig_H6 == c->H6, "dig_H6: got %d want %d (signed char)", k->dig_H6, c->H6);
}

static void test_set_config_registers_and_order(void) {
    bme280_dev_t dev;
    mock_bme280_reset(0x76);
    if (bme280_init(&dev, 0x76) != BME280_OK) { CHECK(0, "init failed"); return; }
    mock_log_clear();
    int rc = bme280_set_config(&dev, BME280_OSRS_X2, BME280_OSRS_X16, BME280_OSRS_X1, BME280_MODE_NORMAL);
    CHECK(rc == BME280_OK, "set_config returned %d", rc);
    uint8_t want_meas = (BME280_OSRS_X2 << 5) | (BME280_OSRS_X16 << 2) | BME280_MODE_NORMAL;
    CHECK(mock_bme280_regs[0xF4] == want_meas, "ctrl_meas (0xF4) = 0x%02X, want 0x%02X",
          mock_bme280_regs[0xF4], want_meas);
    CHECK((mock_bme280_regs[0xF2] & 0x07) == BME280_OSRS_X1, "ctrl_hum (0xF2) = 0x%02X, want osrs_h=1",
          mock_bme280_regs[0xF2]);
    int wh = mock_first_write_to(0xF2), wm = mock_first_write_to(0xF4);
    CHECK(wh >= 0 && wm >= 0 && wh < wm,
          "ctrl_hum must be written BEFORE ctrl_meas (changes to 0xF2 only take effect after a write to 0xF4)");
    CHECK(mock_bme280_effective_ctrl_hum == BME280_OSRS_X1, "humidity oversampling never became effective");
    CHECK(mock_bme280_ro_violations == 0, "driver wrote %d byte(s) to read-only registers",
          mock_bme280_ro_violations);
}

static void test_set_config_rejects_bad_args(void) {
    bme280_dev_t dev;
    mock_bme280_reset(0x76);
    if (bme280_init(&dev, 0x76) != BME280_OK) { CHECK(0, "init failed"); return; }
    mock_log_clear();
    CHECK(bme280_set_config(&dev, 6, 1, 1, BME280_MODE_NORMAL) == BME280_E_PARAM, "osrs_t=6 must be rejected");
    CHECK(bme280_set_config(&dev, 1, 1, 1, 2) == BME280_E_PARAM, "mode=2 must be rejected");
    CHECK(bme280_set_config(NULL, 1, 1, 1, 1) == BME280_E_PARAM, "NULL dev must be rejected");
    CHECK(mock_write_count(0xF2) == 0 && mock_write_count(0xF4) == 0, "rejected config must not touch the bus");
}

static void test_soft_reset(void) {
    bme280_dev_t dev;
    mock_bme280_reset(0x76);
    if (bme280_init(&dev, 0x76) != BME280_OK) { CHECK(0, "init failed"); return; }
    mock_log_clear();
    CHECK(bme280_soft_reset(&dev) == BME280_OK, "soft_reset failed");
    CHECK(mock_bme280_soft_resets == 1, "soft reset requires writing 0xB6 to register 0xE0 exactly once");
    CHECK(mock_delay_total_ms >= 2, "after a soft reset the driver must wait (start-up time 2 ms), waited %u ms",
          (unsigned)mock_delay_total_ms);
}

static void check_measurement(int32_t at, int32_t ap, int32_t ah) {
    bme280_dev_t dev;
    bme280_data_t d;
    mock_bme280_reset(0x76);
    if (bme280_init(&dev, 0x76) != BME280_OK) { CHECK(0, "init failed"); return; }
    mock_bme280_set_raw(at, ap, ah);
    mock_log_clear();
    memset(&d, 0, sizeof d);
    CHECK(bme280_read(&dev, &d) == BME280_OK, "read failed");
    int32_t T = ref_T(at);
    uint32_t P = ref_P(ap), H = ref_H(ah);
    CHECK(d.temperature == T, "raw T=%ld: temperature %ld, want %ld (0.01 degC)", (long)at, (long)d.temperature, (long)T);
    CHECK(d.pressure == P, "raw P=%ld: pressure %lu, want %lu (Q24.8 Pa)", (long)ap, (unsigned long)d.pressure, (unsigned long)P);
    CHECK(d.humidity == H, "raw H=%ld: humidity %lu, want %lu (Q22.10 %%RH)", (long)ah, (unsigned long)d.humidity, (unsigned long)H);
    CHECK(dev.t_fine == ref_t_fine, "t_fine %ld, want %ld", (long)dev.t_fine, (long)ref_t_fine);
}

static void test_read_compensation(void) {
    check_measurement(519888, 415148, 30000);  /* ~ room conditions */
    check_measurement(400000, 300000, 20000);
    check_measurement(600000, 500000, 40000);
}

static void test_read_uses_burst(void) {
    bme280_dev_t dev;
    bme280_data_t d;
    mock_bme280_reset(0x76);
    if (bme280_init(&dev, 0x76) != BME280_OK) { CHECK(0, "init failed"); return; }
    mock_log_clear();
    if (bme280_read(&dev, &d) != BME280_OK) { CHECK(0, "read failed"); return; }
    int burst = 0;
    for (size_t i = 0; i < mock_log_len; i++)
        if (mock_log[i].op == MOCK_READ && mock_log[i].reg <= 0xF7 && mock_log[i].reg + mock_log[i].len >= 0xFF)
            burst = 1;
    CHECK(burst, "data registers 0xF7..0xFE must be read in ONE burst read (datasheet 4: data shadowing)");
    CHECK(bme280_read(&dev, NULL) == BME280_E_PARAM, "NULL output must give BME280_E_PARAM");
}

int main(void) {
    struct { const char *name; void (*fn)(void); } tests[] = {
        {"init_ok_and_chip_id", test_init_ok_and_chip_id},
        {"init_bus_error_and_params", test_init_bus_error_and_params},
        {"calibration_words", test_calibration_words},
        {"set_config_registers_and_order", test_set_config_registers_and_order},
        {"set_config_rejects_bad_args", test_set_config_rejects_bad_args},
        {"soft_reset", test_soft_reset},
        {"read_compensation", test_read_compensation},
        {"read_uses_burst", test_read_uses_burst},
    };
    int n = sizeof tests / sizeof tests[0], passed = 0;
    for (int i = 0; i < n; i++) {
        int before = failures;
        tests[i].fn();
        int ok = failures == before;
        passed += ok;
        printf("[%s] %s\n", ok ? "PASS" : "FAIL", tests[i].name);
    }
    printf("RESULT %d/%d tests passed (%d/%d checks)\n", passed, n, checks - failures, checks);
    return passed == n ? 0 : 1;
}
