# Host tests of stm32u5/sphincsplus_hash.c: the vendored SPHINCS+ built
# twice, as is (ref) and with the replacement on a modelled HASH engine
# (hw); both must give the same keys, signatures, verdicts and hashes.
#   make -C core/embed/sec/hash_processor/tests

ROOT := ../../../../..
SPX := $(ROOT)/vendor/sphincsplus/ref
CRYPTO := $(ROOT)/crypto
WEAK := ../../../crypto/inc

CC ?= cc
CFLAGS := -std=gnu11 -O2 -Wall -Wextra -Werror -DPARAMS=sphincs-sha2-128s
SPX_FLAGS := -I$(SPX) -Wno-unused-parameter -Wno-sign-compare \
	-Wno-incompatible-pointer-types -Wno-unused-function

SPX_SRCS := address.c merkle.c wots.c wotsx1.c utils.c utilsx1.c fors.c \
	sign.c hash_sha2.c
SPX_OBJS := $(SPX_SRCS:.c=.o)

all: test

ref/%.o: $(SPX)/%.c | ref
	$(CC) $(CFLAGS) $(SPX_FLAGS) -c -o $@ $<
hw/%.o: $(SPX)/%.c | hw
	$(CC) $(CFLAGS) $(SPX_FLAGS) -c -o $@ $<
# The weak copies, as crypto/build.rs builds them.
hw/sha2.o: $(SPX)/sha2.c | hw
	$(CC) $(CFLAGS) $(SPX_FLAGS) -include $(WEAK)/sphincsplus_weak_sha2.h -c -o $@ $<
hw/thash_sha2_simple.o: $(SPX)/thash_sha2_simple.c | hw
	$(CC) $(CFLAGS) $(SPX_FLAGS) -include $(WEAK)/sphincsplus_weak_thash.h -c -o $@ $<
ref hw:
	mkdir -p $@

REF_OBJS := $(addprefix ref/,$(SPX_OBJS) sha2.o thash_sha2_simple.o)
HW_OBJS := $(addprefix hw/,$(SPX_OBJS) sha2.o thash_sha2_simple.o)

test_ref: test_sphincsplus_hash.c $(REF_OBJS)
	$(CC) $(CFLAGS) -I$(SPX) -o $@ test_sphincsplus_hash.c $(REF_OBJS)

test_hw: test_sphincsplus_hash.c engine_model.c ../stm32u5/sphincsplus_hash.c $(HW_OBJS)
	$(CC) $(CFLAGS) -I$(SPX) -c -o hw/test.o test_sphincsplus_hash.c
	$(CC) $(CFLAGS) -I$(CRYPTO) -DSPX_HASH_TEST -o $@ engine_model.c \
		../stm32u5/sphincsplus_hash.c $(CRYPTO)/sha2.c $(CRYPTO)/memzero.c \
		hw/test.o $(HW_OBJS)

test: test_ref test_hw
	./test_ref > ref.txt
	./test_hw > hw.txt
	diff ref.txt hw.txt
	grep -q "^verdicts ok$$" hw.txt
	@echo "same keys, signatures, verdicts and hashes: ok"

clean:
	rm -rf ref hw test_ref test_hw ref.txt hw.txt

.PHONY: all test clean
