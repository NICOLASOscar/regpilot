from regpilot.agent import _short_read_hints

HEADER = "typedef struct { uint16_t dig_T1; int16_t dig_T2; uint8_t dig_H1; } foo_calib_t;\n"
FAIL = "  FAIL test_calib:81: dig_T: got 69, want 28485\nRESULT 1/2 tests passed\n"


def test_wide_variable_through_one_byte_helper_is_flagged():
    code = """#include "foo.h"
int foo_init(foo_dev_t *dev) {
    uint16_t t1;
    if (rd(dev->addr, 0x88, (uint8_t*)&t1) != 0) return -1;
    if (rd(dev->addr, 0x8A, (uint8_t *)&dev->calib.dig_T2) != 0) return -1;
    if (rd(dev->addr, 0xA1, &dev->calib.dig_H1) != 0) return -1;
    return 0;
}
"""
    h = _short_read_hints(FAIL, code, "bme280", HEADER)
    assert "ONE register" in h and "hal_i2c_read" in h
    assert "t1 is 2 bytes wide" in h and "dig_T2 is 2 bytes wide" in h
    assert "dig_H1" not in h          # a real 1-byte destination is fine


def test_whole_array_through_one_byte_helper_is_flagged_first():
    code = """#include "foo.h"
int foo_read(foo_dev_t *dev, foo_data_t *out) {
    uint16_t w;
    uint8_t raw[8];
    rd(dev->addr, 0x88, (uint8_t*)&w);
    if (rd(dev->addr, 0xF7, raw) != 0) return -1;
    out->t = raw[0] | raw[1];
    return 0;
}
"""
    h = _short_read_hints(FAIL, code, "bme280", HEADER)
    lines = [l for l in h.splitlines() if l.startswith("- ")]
    assert "raw has 8 bytes" in lines[0] and "raw[1..7]" in lines[0]


def test_correct_burst_and_piecewise_reads_are_not_flagged():
    code = """#include "foo.h"
int foo_read(foo_dev_t *dev, foo_data_t *out) {
    uint8_t raw[8], id[2];
    if (hal_i2c_read(dev->addr, 0xF7, raw, 8) != 0) return -1;
    rd(dev->addr, 0xD0, id);
    rd(dev->addr, 0xD1, &id[1]);
    return 0;
}
int foo_other(foo_dev_t *dev) {
    uint8_t raw[1];
    return hal_i2c_read(dev->addr, 0xD0, raw, 1);
}
"""
    assert _short_read_hints(FAIL, code, "bme280", HEADER) == ""


def test_spi_and_no_hint_without_failures():
    code = """#include "foo.h"
int foo_get(foo_dev_t *dev) {
    uint32_t f;
    return rd(0x06, (uint8_t *)&f);
}
"""
    h = _short_read_hints(FAIL, code, "sx1272")
    assert "hal_spi_read(first_reg, buf, N)" in h and "f is 4 bytes wide" in h
    assert _short_read_hints("RESULT 2/2 tests passed", code, "sx1272") == ""
    assert _short_read_hints("COMPILATION FAILED:\nx.c:1: error", code, "sx1272") == ""


def test_array_read_gets_the_exact_block_call_for_the_bytes_it_uses():
    # per call: same arguments + the number of bytes indexed before the buffer is refilled
    code = """#include "foo.h"
int foo_init(foo_dev_t *dev) {
    uint8_t buf[26];
    uint8_t one[4];
    if (rd(dev->addr, 0x88, buf) != 0) return -1;
    dev->calib.dig_T1 = (buf[0] << 8) | buf[1];
    if (rd(dev->addr, 0x8A, buf) != 0) return -1;
    dev->calib.dig_T2 = buf[0] | buf[1] | buf[0x1F];
    if (hal_i2c_read(dev->addr, 0xA1, one, 1) != 0) return -1;
    dev->calib.dig_H1 = one[0];
    return 0;
}
"""
    lines = [l for l in _short_read_hints(FAIL, code, "bme280", HEADER).splitlines()
             if l.startswith("- ")]
    assert "Replace it by `hal_i2c_read(dev->addr, 0x88, buf, 2)`" in lines[0]
    assert "buf[0..1]" in lines[0]
    assert "`hal_i2c_read(dev->addr, 0x8A, buf, 26)`" in lines[1]   # capped at the array size
    assert "one has 4 bytes" in lines[2] and "Replace" not in lines[2]   # only one[0] is used


def test_no_replacement_through_a_reader_that_reorders_its_arguments():
    code = """#include "foo.h"
static int get(uint8_t *v, uint8_t reg) { return hal_spi_read(reg, v, 1); }
int foo_read(foo_dev_t *dev, foo_data_t *out) {
    uint8_t raw[3];
    if (get(raw, 0x06) != 0) return -1;
    out->t = raw[0] | raw[2];
    return 0;
}
"""
    h = _short_read_hints(FAIL, code, "sx1272")
    assert "raw has 3 bytes" in h and "Replace" not in h
