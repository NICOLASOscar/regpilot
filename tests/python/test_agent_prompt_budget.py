"""_prompt_budget / _strip_comments: prompt + answer must fit in num_ctx (no server-side shift)."""
from regpilot.agent import (ANSWER_GROWTH_TOKENS, CHARS_PER_TOKEN, GEN_RESERVE_TOKENS,
                            MIN_CHARS_PER_TOKEN, NUM_PREDICT, _prompt_budget, _strip_comments)

CTX = 8192


def test_defaults_before_any_measurement():
    assert _prompt_budget(CTX) == int((CTX - GEN_RESERVE_TOKENS) * CHARS_PER_TOKEN)


def test_measured_ratio_and_answer_keep_the_window():
    # mac bme280-20261114-213120 turn 7: 16093 chars were 6837 tokens, drivers ran ~2700 tokens
    chars, tokens, answer = 16093, 6837, 2700
    budget = _prompt_budget(CTX, chars, tokens, answer)
    assert budget < _prompt_budget(CTX)
    assert budget / (chars / tokens) + answer + ANSWER_GROWTH_TOKENS <= CTX


def test_ratio_is_bounded():
    # a sparse first prompt must not raise the guess; a broken count must not collapse it
    assert _prompt_budget(CTX, 30000, 5000) == _prompt_budget(CTX)
    assert _prompt_budget(CTX, 1000, 5000) == int((CTX - GEN_RESERVE_TOKENS) * MIN_CHARS_PER_TOKEN)
    assert _prompt_budget(CTX, 16000, 0) == _prompt_budget(CTX)


def test_reserve_is_bounded():
    assert _prompt_budget(CTX, answer_tokens=500) == _prompt_budget(CTX)   # short answer: default
    assert _prompt_budget(CTX, answer_tokens=10 * NUM_PREDICT) == int((CTX - NUM_PREDICT) * CHARS_PER_TOKEN)


CODE = '''#include "foo.h"
/* block
   comment */
// Parse k1: 0x88/0x89
int foo_init(foo_dev_t *dev) {   // trailing note
    const char *s = "a//b /* c */"; char q = '"'; /* mid */ int y = 1;

    return y; /* spans
    two lines */
}
'''


def test_strip_comments_keeps_code_and_literals():
    out = _strip_comments(CODE)
    assert "Parse" not in out and "block" not in out and "trailing" not in out and "spans" not in out
    assert out.splitlines()[:2] == ['#include "foo.h"', "int foo_init(foo_dev_t *dev) {"]
    assert '"a//b /* c */"; char q = \'"\';' in out and "int y = 1;" in out
    assert "\n\n    return y;\n}" in out     # blank lines of the code itself are kept


def test_strip_comments_leaves_comment_free_code_alone():
    code = "int f(void) {\n    return 0;   \n}\n"
    assert _strip_comments(code) == code
