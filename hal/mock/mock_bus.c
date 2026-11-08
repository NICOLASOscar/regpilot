#include "mock_bus.h"

#include <string.h>

mock_txn_t mock_log[MOCK_LOG_MAX];
size_t mock_log_len;
uint32_t mock_delay_total_ms;

void mock_log_clear(void) {
    memset(mock_log, 0, sizeof mock_log);
    mock_log_len = 0;
    mock_delay_total_ms = 0;
}

static int touches(const mock_txn_t *t, uint8_t reg) {
    return reg >= t->reg && (size_t)(reg - t->reg) < t->len;
}

int mock_first_write_to(uint8_t reg) {
    for (size_t i = 0; i < mock_log_len; i++)
        if (mock_log[i].op == MOCK_WRITE && touches(&mock_log[i], reg)) return (int)i;
    return -1;
}

int mock_write_count(uint8_t reg) {
    int n = 0;
    for (size_t i = 0; i < mock_log_len; i++)
        if (mock_log[i].op == MOCK_WRITE && touches(&mock_log[i], reg)) n++;
    return n;
}

void hal_delay_ms(uint32_t ms) { mock_delay_total_ms += ms; }
