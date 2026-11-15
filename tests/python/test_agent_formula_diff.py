"""_listing_diff: which statements of the datasheet reference code the driver changed (generic)."""
from regpilot.agent import WRONG_MARK, _canon_expr, _listing_diff

HEADER = """
typedef struct { uint16_t k1; int16_t k2; int16_t k3; } foo_calib_t;
typedef struct { uint8_t addr; foo_calib_t calib; int32_t fine; } foo_dev_t;
int foo_init(foo_dev_t *dev, uint8_t addr);
"""

LISTING = """// Returns the value, resolution 0.01.
static int32_t FOO_conv_a(foo_dev_t *dev, int32_t adc) {
int32_t v, w;
v = (adc>>3) - ((int32_t)dev->calib.k1<<1);
w = (((adc << 14) - (((int32_t)dev->calib.k2) << 20)) >> 15) * ((v * ((int32_t)dev->calib.k3) + ((int32_t)8192)) >> 14);
w = (w < 0 ? 0 : w);
dev->fine = v + w;
return w;
}
// Returns the other value.
static uint32_t FOO_conv_b(foo_dev_t *dev, int32_t adc) {
int64_t p;
p = ((int64_t)dev->fine) - 128000;
p = (p * (int64_t)dev->calib.k3) >> 8;
return (uint32_t)p;
}"""

SAME = """
int foo_read(foo_dev_t *dev, int32_t raw) {
    int32_t t = (raw >> 3) - ((int32_t)dev->calib.k1 << 1);
    int32_t h = (((raw << 14) - (((int32_t)dev->calib.k2) << 20)) >> 15) * ((t * ((int32_t)dev->calib.k3) + 8192) >> 14);
    h = h < 0 ? 0 : h;
    dev->fine = t + h;
    int64_t q = (int64_t)dev->fine - 128000;
    q = q * (int64_t)dev->calib.k3 >> 8;
    return (int)q;
}
"""


def test_canon_ignores_spacing_redundant_parens_and_local_names():
    f = {"k1", "fine"}
    assert _canon_expr("((a * b) >> 3)", f) == _canon_expr("x*y>>3", f)
    assert _canon_expr("((int32_t)76800)", f) == _canon_expr("76800", f)
    assert _canon_expr("dev->calib.k1 + 1", f) == _canon_expr("k1 + 1", f)
    # a moved parenthesis, another field or a 64-bit cast IS a difference
    assert _canon_expr("a - (b << 20)", f) != _canon_expr("a - b << 20", f)
    assert _canon_expr("dev->calib.k1", f) != _canon_expr("dev->fine", f)
    assert _canon_expr("((int64_t)1) << 47", f) != _canon_expr("1 << 47", f)


def test_same_code_with_other_names_has_no_difference():
    assert _listing_diff(LISTING, SAME, HEADER) == ([], "")


def test_split_statement_is_quoted_with_the_datasheet_statement():
    split = SAME.replace(
        "    int32_t h = (((raw << 14) - (((int32_t)dev->calib.k2) << 20)) >> 15) * ((t * ((int32_t)dev->calib.k3) + 8192) >> 14);\n",
        "    int32_t h = ((raw << 14) - ((int32_t)dev->calib.k2) << 20) >> 15;\n"
        "    h = h * ((h * ((int32_t)dev->calib.k3) + 8192) >> 14);\n")
    changed, missing = _listing_diff(LISTING, split, HEADER)
    assert missing == "" and len(changed) == 1
    line = changed[0]
    assert line.startswith("- in FOO_conv_a: `h = ((raw << 14)") and WRONG_MARK in line
    assert "`h = h * ((h * ((int32_t)dev->calib.k3) + 8192) >> 14);`" in line
    # the datasheet statement is given whole, to be copied
    assert line.endswith("ONE statement there: `w = (((adc << 14) - (((int32_t)dev->calib.k2) << 20)) >> 15)"
                         " * ((v * ((int32_t)dev->calib.k3) + ((int32_t)8192)) >> 14);`")


def test_function_not_followed_is_listed_whole_and_none_when_nothing_matches():
    other = SAME.replace("q = q * (int64_t)dev->calib.k3 >> 8;", "q = q / 3;") \
                .replace("(int64_t)dev->fine - 128000", "dev->fine * 2")
    changed, missing = _listing_diff(LISTING, other, HEADER)
    assert changed == []
    assert missing.startswith("// Returns the other value.\nstatic uint32_t FOO_conv_b(")
    assert "FOO_conv_a" not in missing
    assert _listing_diff(LISTING, "int foo_read(foo_dev_t *dev) { int v = dev->fine * 3; return v; }",
                         HEADER) is None
