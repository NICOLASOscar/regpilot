"""_c_listing: datasheet reference code -> C that fits the driver header (generic rewrite)."""
from regpilot.agent import _c_listing, _struct_paths

HEADER = """
typedef struct { uint16_t k1; int16_t k2; } foo_calib_t;
typedef struct { uint8_t addr; foo_calib_t calib; int32_t fine; } foo_dev_t;
int foo_init(foo_dev_t *dev, uint8_t addr);
"""

PAGE = """0xE7
k2
signed char
3.1 Conversion formulas
The data type "FOO_S32_t" should define a 32 bit signed integer.
// Returns the value, resolution 0.01. Output value of 5123 equals
51.23 units.
FOO_S32_t fine;
FOO_S32_t FOO_conv_int32(FOO_S32_t adc)
{
FOO_S32_t v;
v = (((adc>>3) - ((FOO_S32_t)k1<<1)) * ((FOO_S32_t)k2))
>> 12;
if (v == 0)
{
return 0; // avoid division by zero
}
fine = v;
return (FOO_U32_t)(fine * 5 + 128) >> 8;
}
"""


def test_struct_paths_from_header():
    paths, dev = _struct_paths(HEADER)
    assert dev == "foo_dev_t *dev"
    assert paths["k1"] == "dev->calib.k1" and paths["fine"] == "dev->fine" and paths["addr"] == "dev->addr"


def test_c_listing_joins_maps_and_drops_prose():
    c = _c_listing(PAGE, HEADER)
    assert "signed char" not in c and "should define" not in c
    assert "// Returns the value, resolution 0.01. Output value of 5123 equals 51.23 units." in c
    assert "static int32_t FOO_conv_int32(foo_dev_t *dev, int32_t adc) {" in c
    # a statement wrapped by the PDF stays one line, with its `>> 12` tail
    assert "v = (((adc>>3) - ((int32_t)dev->calib.k1<<1)) * ((int32_t)dev->calib.k2)) >> 12;" in c
    assert "if (v == 0) {\nreturn 0;\n}" in c
    assert "dev->fine = v;" in c and "(uint32_t)(dev->fine * 5 + 128)" in c
    assert "int32_t fine;" not in c and "// (fine is dev->fine)" in c


def test_c_listing_needs_a_function():
    assert _c_listing("Frf = Fxosc * Frf(23,0) / 2^19\nThe step is 61 Hz.", HEADER) == ""
