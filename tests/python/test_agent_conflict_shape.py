from regpilot.agent import _stall_hints

READ = ("bme280.c:63:5: error: conflicting types for ‘bme280_read’; have ‘int(bme280_dev_t *, int32_t *, "
        "int32_t *, int32_t *)’ {aka ‘int(bme280_dev_t *, int *, int *, int *)’}\n"
        "   63 | int bme280_read(bme280_dev_t *dev, int32_t *temp, int32_t *press, int32_t *humid) {\n")
TYPEDEF = "bme280.c:30:3: error: conflicting types for ‘bme280_calib_t’; have ‘struct <anonymous>’\n"
CFG = ("bme280.c:76:5: error: conflicting types for ‘bme280_set_config’; have ‘int(uint8_t,  uint8_t,  "
       "uint8_t,  uint8_t)’\n")


def test_struct_out_param_fields_named_from_header():
    h = _stall_hints(READ, "bme280")
    assert "ONE parameter `bme280_data_t *out`" in h
    assert "out->temperature = ...;" in h and "out->humidity = ...;" in h


def test_header_typedef_redefinition():
    h = _stall_hints(TYPEDEF, "bme280")
    assert "bme280_calib_t is already defined in bme280.h" in h
    assert "ONE parameter" not in h


def test_device_handle_not_reported_as_output():
    h = _stall_hints(CFG, "bme280")
    assert "copy the prototypes exactly" in h
    assert "ONE parameter" not in h


def test_matching_struct_param_no_hint():
    err = ("x.c:1:5: error: conflicting types for ‘bme280_read’; have ‘int(bme280_dev_t *, "
           "bme280_data_t *, int)’\n")
    assert "ONE parameter" not in _stall_hints(err, "bme280")
