# Checks that need neither Ollama, a GPU nor the datasheets.
CC      ?= gcc
CFLAGS  := -std=c11 -O1 -g -Wall -Wextra -fsanitize=address,undefined -fno-sanitize=shift-base
INC     := -Ihal -Ihal/mock -Ispecs
MOCKS   := $(wildcard hal/mock/*.c)
BUILD   := build

.PHONY: check test-python example-bme280 testbenches clean

check: test-python testbenches example-bme280

test-python:
	python -m pytest -q tests/python

# The hand-written C testbenches and mocks must compile (a test file + mocks, no driver: link skipped).
testbenches: | $(BUILD)
	$(CC) $(CFLAGS) $(INC) -c tests/bme280/test_bme280.c -o $(BUILD)/test_bme280.o
	$(CC) $(CFLAGS) $(INC) -c tests/sx1272/test_sx1272.c -o $(BUILD)/test_sx1272.o
	$(foreach m,$(MOCKS),$(CC) $(CFLAGS) $(INC) -c $(m) -o $(BUILD)/$(notdir $(m:.c=.o)) &&) true

# Driver written by the agent (Qwen3 4B, MacBook Air M2, 15/11) re-run against the testbench.
example-bme280: | $(BUILD)
	$(CC) $(CFLAGS) -Wno-parentheses $(INC) examples/bme280-m2/bme280.c $(MOCKS) \
	    tests/bme280/test_bme280.c -o $(BUILD)/example_bme280
	./$(BUILD)/example_bme280 | tail -n 1
	./$(BUILD)/example_bme280 | grep -q "RESULT 8/8"

$(BUILD):
	mkdir -p $(BUILD)

clean:
	rm -rf $(BUILD)
