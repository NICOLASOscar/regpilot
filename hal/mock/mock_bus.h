/* Shared transaction log for the register mocks: lets hand-written tests check
 * SEQUENCES (write ordering, burst reads), not just final register values. */
#ifndef REGPILOT_MOCK_BUS_H
#define REGPILOT_MOCK_BUS_H

#include <stddef.h>
#include <stdint.h>

#define MOCK_LOG_MAX 512

typedef enum { MOCK_READ = 0, MOCK_WRITE = 1 } mock_op_t;

typedef struct {
    mock_op_t op;
    uint8_t reg;      /* first register of the transaction */
    size_t len;       /* bytes transferred */
    uint8_t data[32]; /* first bytes (writes: values written) */
} mock_txn_t;

extern mock_txn_t mock_log[MOCK_LOG_MAX];
extern size_t mock_log_len;
extern uint32_t mock_delay_total_ms;

void mock_log_clear(void);
/* index of the first WRITE transaction touching `reg`, or -1 */
int mock_first_write_to(uint8_t reg);
/* number of write transactions touching `reg` */
int mock_write_count(uint8_t reg);

#endif
