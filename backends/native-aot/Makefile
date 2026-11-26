HOST_CC    ?= gcc
AARCH64_CC ?= aarch64-linux-gnu-gcc
AR         ?= ar
PYTHON     ?= python3

CORE_INC   := ../../core/include
AOT_TOOL   := ../../tools/aot_recompiler/arm64_to_c.py
BUILD_DIR  := build
A64_DIR    := $(BUILD_DIR)/aarch64

LIBS_DIR   ?= $(if $(wildcard ../../extracted/libs/liblhdcv5.so),../../extracted/libs,../../extracted/sysroot/system/lib64)

CFLAGS_AOT := -std=c11 -O2 -fPIC -fno-strict-aliasing -Wall -Wno-unused-label -Wno-unused-variable -Iinclude
CFLAGS_HOST := -std=c11 -O2 -fPIC -Wall -Wextra -I$(CORE_INC) -Iinclude

V5_C := $(BUILD_DIR)/lhdcv5_aot.c
V3_C := $(BUILD_DIR)/lhdcv3_aot.c

LIB_A  := $(BUILD_DIR)/liblhdc_native.a
LIB_SO := $(BUILD_DIR)/liblhdc_native.so
TEST_BIN := $(BUILD_DIR)/test_bitexact

.PHONY: all codegen test test-aarch64 clean

all: $(LIB_A) $(LIB_SO)

$(BUILD_DIR):
	mkdir -p $(BUILD_DIR)

codegen: $(V5_C) $(V3_C)

$(V5_C): $(LIBS_DIR)/liblhdcv5.so $(LIBS_DIR)/liblhdcv5BT_enc.so $(AOT_TOOL) | $(BUILD_DIR)
	$(PYTHON) $(AOT_TOOL) --prefix lhdcv5 --out $@ $(LIBS_DIR)/liblhdcv5.so $(LIBS_DIR)/liblhdcv5BT_enc.so

$(V3_C): $(LIBS_DIR)/liblhdc.so $(LIBS_DIR)/liblhdcBT_enc.so $(AOT_TOOL) | $(BUILD_DIR)
	$(PYTHON) $(AOT_TOOL) --prefix lhdcv3 --out $@ $(LIBS_DIR)/liblhdc.so $(LIBS_DIR)/liblhdcBT_enc.so

$(BUILD_DIR)/lhdcv5_aot.o: $(V5_C) include/lhdc_aot_rt.h
	$(HOST_CC) $(CFLAGS_AOT) -c $< -o $@

$(BUILD_DIR)/lhdcv3_aot.o: $(V3_C) include/lhdc_aot_rt.h
	$(HOST_CC) $(CFLAGS_AOT) -c $< -o $@

$(BUILD_DIR)/lhdc_native_backend.o: src/lhdc_native_backend.c include/lhdc_native_backend.h include/lhdc_aot_rt.h | $(BUILD_DIR)
	$(HOST_CC) $(CFLAGS_HOST) -c $< -o $@

$(LIB_A): $(BUILD_DIR)/lhdcv5_aot.o $(BUILD_DIR)/lhdcv3_aot.o $(BUILD_DIR)/lhdc_native_backend.o
	$(AR) rcs $@ $^

$(LIB_SO): $(BUILD_DIR)/lhdcv5_aot.o $(BUILD_DIR)/lhdcv3_aot.o $(BUILD_DIR)/lhdc_native_backend.o
	$(HOST_CC) -shared -o $@ $^ -lm

$(TEST_BIN): tests/test_bitexact.c $(LIB_A) ../android-bionic-qemu/build/liblhdc_bridge.a
	$(HOST_CC) $(CFLAGS_HOST) -I../android-bionic-qemu/client $< $(LIB_A) ../android-bionic-qemu/build/liblhdc_bridge.a -lm -o $@

test: $(TEST_BIN)
	$(MAKE) -C ../android-bionic-qemu worker client
	LHDC_SYSROOT=../../extracted/sysroot LHDC_WORKER_BIN=../android-bionic-qemu/build/lhdc-codec-worker $(TEST_BIN)

AARCH64_HAS_LIBC := $(shell printf '#include <math.h>\n' | $(AARCH64_CC) -E - >/dev/null 2>&1 && echo yes)

test-aarch64: $(V5_C) $(V3_C)
ifeq ($(AARCH64_HAS_LIBC),yes)
	mkdir -p $(A64_DIR)
	$(AARCH64_CC) $(CFLAGS_AOT) -c $(V5_C) -o $(A64_DIR)/lhdcv5_aot.o
	$(AARCH64_CC) $(CFLAGS_AOT) -c $(V3_C) -o $(A64_DIR)/lhdcv3_aot.o
	$(AARCH64_CC) $(CFLAGS_HOST) -c src/lhdc_native_backend.c -o $(A64_DIR)/lhdc_native_backend.o
	$(AR) rcs $(A64_DIR)/liblhdc_native.a $(A64_DIR)/lhdcv5_aot.o $(A64_DIR)/lhdcv3_aot.o $(A64_DIR)/lhdc_native_backend.o
	@echo "AArch64 static library built: $(A64_DIR)/liblhdc_native.a"
else
	@echo "SKIP test-aarch64: $(AARCH64_CC) lacks target <math.h>/libc sysroot (use native ARM64 Linux host or full aarch64-linux-gnu sysroot)"
endif

clean:
	rm -rf $(BUILD_DIR)
