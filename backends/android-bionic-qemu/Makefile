HOST_ARCH    := $(shell uname -m)
QEMU_AARCH64 ?= /usr/bin/qemu-aarch64-static
AARCH64_CC   ?= aarch64-linux-gnu-gcc
HOST_CC      ?= gcc
AR           ?= ar
SYSROOT      ?= ../../extracted/sysroot
CORE_INC     := ../../core/include
BUILD_DIR    := build

ifeq ($(HOST_ARCH),aarch64)
WORKER_RUNNER := $(SYSROOT)/system/bin/linker64
else
WORKER_RUNNER := $(QEMU_AARCH64) -E LD_LIBRARY_PATH=/system/lib64 -L $(SYSROOT)
endif

WORKER_BIN   := $(BUILD_DIR)/lhdc-codec-worker
BRIDGE_LIB_A := $(BUILD_DIR)/liblhdc_bridge.a
BRIDGE_LIB_SO:= $(BUILD_DIR)/liblhdc_bridge.so
TEST_BIN     := $(BUILD_DIR)/test_bridge

.PHONY: all worker client test clean

all: worker client $(TEST_BIN)

$(BUILD_DIR):
	mkdir -p $(BUILD_DIR)

worker: $(WORKER_BIN)

$(WORKER_BIN): worker/crt_start.S worker/worker.c $(CORE_INC)/lhdc_ipc.h | $(BUILD_DIR)
	$(AARCH64_CC) -O2 -Wall -Wextra -fPIE -pie -ffreestanding -fno-builtin -nostdlib \
		-I$(CORE_INC) \
		-Wl,--dynamic-linker=/system/bin/linker64 \
		-Wl,--allow-shlib-undefined \
		-L$(SYSROOT)/system/lib64 \
		-L$(SYSROOT)/apex/com.android.runtime/lib64/bionic \
		worker/crt_start.S worker/worker.c -lc -ldl -lm \
		-o $(WORKER_BIN)

client: $(BRIDGE_LIB_A) $(BRIDGE_LIB_SO)

$(BUILD_DIR)/lhdc_bridge.o: client/lhdc_bridge.c client/lhdc_bridge.h $(CORE_INC)/lhdc_ipc.h $(CORE_INC)/lhdc_codec_api.h | $(BUILD_DIR)
	$(HOST_CC) -O2 -Wall -Wextra -fPIC -I$(CORE_INC) -Iclient -c client/lhdc_bridge.c -o $@

$(BRIDGE_LIB_A): $(BUILD_DIR)/lhdc_bridge.o
	$(AR) rcs $@ $<

$(BRIDGE_LIB_SO): $(BUILD_DIR)/lhdc_bridge.o
	$(HOST_CC) -shared -o $@ $<

$(TEST_BIN): tests/test_bridge.c $(BRIDGE_LIB_A) | $(BUILD_DIR)
	$(HOST_CC) -O2 -Wall -Wextra -I$(CORE_INC) -Iclient tests/test_bridge.c $(BRIDGE_LIB_A) -lm -o $@

test: all
ifeq ($(HOST_ARCH),aarch64)
	LD_LIBRARY_PATH=$(SYSROOT)/system/lib64 $(SYSROOT)/system/bin/linker64 $(WORKER_BIN) --self-test
else
	$(QEMU_AARCH64) -E LD_LIBRARY_PATH=/system/lib64 -L $(SYSROOT) $(WORKER_BIN) --self-test
endif
	LHDC_SYSROOT=$(SYSROOT) LHDC_WORKER_BIN=$(WORKER_BIN) $(TEST_BIN)

clean:
	rm -rf $(BUILD_DIR)
