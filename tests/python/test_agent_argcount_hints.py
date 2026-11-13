from regpilot.agent import _stall_hints

RD = """bme280.c:69:9: error: too many arguments to function ‘rd’; expected 3, have 4
   69 |     if (rd(dev->i2c_addr, 0x00, data, 8) != 0) return BME280_E_BUS;
"""


def test_rd_with_length_points_to_hal_block_read():
    h = _stall_hints(RD, "bme280")
    assert "rd() moves exactly ONE byte (expected 3, you pass 4)" in h
    assert "hal_i2c_read(uint8_t dev_addr, uint8_t reg, uint8_t *data, size_t len);" in h


def test_header_function_shows_prototype():
    err = "x.c:5:5: error: too few arguments to function ‘bme280_read’; expected 2, have 1\n"
    h = _stall_hints(err, "bme280")
    assert "bme280_read() takes exactly these parameters (expected 2, you pass 1): int bme280_read(" in h


def test_own_helper_without_expected_count():
    err = "x.c:5:5: error: too many arguments to function ‘my_helper’\n"
    h = _stall_hints(err, "bme280")
    assert "my_helper() is called with a different number of arguments" in h


def test_no_hint_without_arg_count_error():
    assert "arguments" not in _stall_hints("x.c:1:1: error: expected ‘;’\n", "bme280")
