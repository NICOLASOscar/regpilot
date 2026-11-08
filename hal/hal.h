/* RegPilot minimal hardware abstraction layer.
 * Generated drivers talk to the bus ONLY through these functions, so the same driver
 * runs against the host mocks (hal/mock/) and against a real MCU port.
 * All bus functions return 0 on success and a negative value on bus error (e.g. NACK). */
#ifndef REGPILOT_HAL_H
#define REGPILOT_HAL_H

#include <stddef.h>
#include <stdint.h>

/* I2C: write `len` bytes to consecutive registers starting at `reg`. */
int hal_i2c_write(uint8_t dev_addr, uint8_t reg, const uint8_t *data, size_t len);
/* I2C: read `len` bytes from consecutive registers starting at `reg` (one transaction). */
int hal_i2c_read(uint8_t dev_addr, uint8_t reg, uint8_t *data, size_t len);

/* SPI (register-oriented; the HAL handles chip select and the address R/W bit). */
int hal_spi_write(uint8_t reg, const uint8_t *data, size_t len);
int hal_spi_read(uint8_t reg, uint8_t *data, size_t len);

void hal_delay_ms(uint32_t ms);

#endif
