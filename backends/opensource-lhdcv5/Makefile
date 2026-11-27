CC ?= gcc
AR ?= ar

CORE_DIR   := ../../core
VENDOR_DIR := third_party/lhdcv5_enc
DEC_DIR    := ../../work/lhdcv5_decoder/decoder
BUILD_DIR  := build

CFLAGS_C99 := -std=c99 -O3 -fPIC -Wall -Wextra -I$(VENDOR_DIR)/include -I$(VENDOR_DIR)/src
CFLAGS_API := -std=c11 -O3 -fPIC -Wall -Wextra -I$(CORE_DIR)/include -Iinclude -I$(VENDOR_DIR)/include

VENDOR_SRCS := $(wildcard $(VENDOR_DIR)/src/*.c)
VENDOR_OBJS := $(patsubst $(VENDOR_DIR)/src/%.c,$(BUILD_DIR)/v5_%.o,$(VENDOR_SRCS))

OS_OBJ      := $(BUILD_DIR)/lhdc_opensource_backend.o
UNIFIED_OBJ := $(BUILD_DIR)/lhdc_unified_backend.o

LIB_OS      := $(BUILD_DIR)/liblhdc_opensource.a
LIB_UNIFIED := $(BUILD_DIR)/liblhdc_unified.a
TEST_BIN    := $(BUILD_DIR)/test_opensource

DEC_SRCS := \
	$(DEC_DIR)/lhdc_dec.c \
	$(DEC_DIR)/lhdc_bit_reader.c \
	$(DEC_DIR)/lhdc_entropy_dec.c \
	$(DEC_DIR)/lhdc_imdct.c \
	$(DEC_DIR)/lhdc_sns_synth.c \
	$(DEC_DIR)/lhdc_tables.c \
	$(DEC_DIR)/lhdc_diag_config.c

.PHONY: all test clean

all: $(LIB_OS) $(LIB_UNIFIED)

$(BUILD_DIR):
	mkdir -p $(BUILD_DIR)

$(BUILD_DIR)/v5_%.o: $(VENDOR_DIR)/src/%.c | $(BUILD_DIR)
	$(CC) $(CFLAGS_C99) -c $< -o $@

$(OS_OBJ): src/lhdc_opensource_backend.c include/lhdc_opensource_backend.h $(CORE_DIR)/include/lhdc_codec_api.h | $(BUILD_DIR)
	$(CC) $(CFLAGS_API) -c $< -o $@

$(UNIFIED_OBJ): $(CORE_DIR)/src/lhdc_unified_backend.c $(CORE_DIR)/include/lhdc_unified_backend.h include/lhdc_opensource_backend.h | $(BUILD_DIR)
	$(CC) $(CFLAGS_API) -c $< -o $@

$(LIB_OS): $(VENDOR_OBJS) $(OS_OBJ)
	$(AR) rcs $@ $^

$(LIB_UNIFIED): $(VENDOR_OBJS) $(OS_OBJ) $(UNIFIED_OBJ)
	$(AR) rcs $@ $^

$(TEST_BIN): tests/test_opensource.c $(LIB_UNIFIED)
	$(CC) $(CFLAGS_API) -I$(DEC_DIR) -DLHDC_HOST_BUILD $< $(DEC_SRCS) $(LIB_UNIFIED) -ldl -lpthread -lm -o $@

test: $(TEST_BIN)
	./$(TEST_BIN)

clean:
	rm -rf $(BUILD_DIR)
