# Host test of the hash backends, the HASH peripheral backend on a mock,
# and the WOTS leaf against vendored sphincsplus:
#   make -C core/embed/sec/slh/tests PYTHON=.venv/bin/python
ROOT := ../../../../..
CRYPTO := $(ROOT)/crypto
REF := $(ROOT)/vendor/sphincsplus/ref
SRCS := ../slh_hash.c ../bench/slh_bench_sha2.c ../slh_hash_keccak.c \
	../slh_hash_blake2.c ../slh_wots.c ../stm32u5/slh_hash_sha2_hw.c ../bench/slh_bench_sha2_hw_ctx.c \
	../bench/slh_bench.c test_slh_hash.c mock_state.c \
	$(CRYPTO)/sha2.c $(CRYPTO)/sha3.c $(CRYPTO)/blake2s.c \
	$(CRYPTO)/blake2b.c $(CRYPTO)/memzero.c
REF_SRCS := ref_leaf.c $(REF)/address.c $(REF)/hash_sha2.c $(REF)/sha2.c \
	$(REF)/thash_sha2_simple.c $(REF)/utils.c $(REF)/utilsx1.c \
	$(REF)/wots.c $(REF)/wotsx1.c
CFLAGS := -std=gnu11 -O2 -Wall -Wextra -Werror -I../inc -I.. -I. \
	-I$(CRYPTO) -DSLH_HASH_SHA2_HW=1 -DSLH_HW_MOCK
REF_CFLAGS := -std=gnu11 -O2 -I$(REF) -DPARAMS=sphincs-sha2-128s
SIGN_SRCS := $(filter-out test_slh_hash.c,$(SRCS)) ../slh_sign.c \
	test_slh_sign.c $(CRYPTO)/hmac.c $(CRYPTO)/options.h
SIGN_REF_SRCS := ref_sign.c $(REF)/address.c $(REF)/fors.c \
	$(REF)/hash_sha2.c $(REF)/merkle.c $(REF)/sha2.c $(REF)/sign.c \
	$(REF)/thash_sha2_simple.c $(REF)/utils.c $(REF)/utilsx1.c \
	$(REF)/wots.c $(REF)/wotsx1.c
PYTHON ?= python3

test: test_slh_hash test_slh_sign test_shrincs test_shrincs_only \
		test_secure_bench profiles
	./test_slh_hash | $(PYTHON) check_slh_hash.py
	./test_slh_sign
	./test_shrincs
	./test_shrincs_only x
	./test_secure_bench

ref_sign.o: $(SIGN_REF_SRCS)
	$(CC) $(REF_CFLAGS) -r -nostdlib -o $@ $(SIGN_REF_SRCS)

test_slh_sign: $(SIGN_SRCS) ref_sign.o ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) -o $@ $(filter %.c,$(SIGN_SRCS)) ref_sign.o

ref.o: $(REF_SRCS)
	$(CC) $(REF_CFLAGS) -r -nostdlib -o $@ $(REF_SRCS)

test_slh_hash: $(SRCS) ref.o ../inc/sec/slh_hash.h ../inc/sec/slh_bench.h slh_hw_mock.h
	$(CC) $(CFLAGS) -o $@ $(SRCS) ref.o

# SHRINCS (slh_shrincs.c: the stateful scheme and its stateless fallback on
# this signer) against the official BIP test vectors.
SHRINCS_SRCS := $(filter-out test_slh_sign.c,$(filter %.c,$(SIGN_SRCS))) \
	../slh_shrincs.c test_shrincs.c

test_shrincs: $(SHRINCS_SRCS) ../inc/sec/slh_shrincs.h ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) -o $@ $(SHRINCS_SRCS)

# SHRINCS as the only set: SLH_MAX_SIG_BYTES is then one SHRINCS signature.
test_shrincs_only: $(SHRINCS_SRCS) ../inc/sec/slh_shrincs.h ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) -DSLH_HAVE_128S=0 -DSLH_HAVE_128F=0 -DSLH_HAVE_DRAFTS=0 \
		-DSLH_HAVE_EIP8504=0 -o $@ $(SHRINCS_SRCS)

# The benchmark app's secure entry point; `vectors` regenerates its known
# answers (bench/slh_secure_bench_vectors.h).
SECURE_SRCS := $(filter-out test_slh_sign.c,$(filter %.c,$(SIGN_SRCS))) \
	../slh_shrincs.c ../bench/slh_secure_bench.c test_secure_bench.c

test_secure_bench: $(SECURE_SRCS) ../inc/sec/slh_secure_bench.h \
		../bench/slh_secure_bench_vectors.h \
		../bench/slh_secure_bench_official.h
	$(CC) $(CFLAGS) -o $@ $(SECURE_SRCS)

vectors: test_secure_bench
	./test_secure_bench gen

# The secure entry point under the smaller profiles (slh_config.h):
# 128S_SHRINCS as secmon builds it, ALL_BUT_128F as the kernel does.
test_secure_bench_128s_shrincs: $(SECURE_SRCS)
	$(CC) $(CFLAGS) -DSLH_PROFILE_128S_SHRINCS -o $@ $(filter-out ../slh_hash_keccak.c ../slh_hash_blake2.c,$(SECURE_SRCS))

test_secure_bench_all_but_128f: $(SECURE_SRCS)
	$(CC) $(CFLAGS) -DSLH_PROFILE_ALL_BUT_128F -o $@ $(SECURE_SRCS)

# The redundant computation without verify: the passes compared only.
test_secure_bench_no_verify: $(SECURE_SRCS)
	$(CC) $(CFLAGS) -DSLH_HAVE_VERIFY=0 -o $@ $(SECURE_SRCS)

profiles: test_secure_bench_128s_shrincs test_secure_bench_all_but_128f \
		test_secure_bench_no_verify
	./test_secure_bench_128s_shrincs
	./test_secure_bench_all_but_128f
	./test_secure_bench_no_verify

# Official FIPS 205 vectors: ACVP_DIR holds keyGen.json, sigGen.json and
# sigVer.json from usnistgov/ACVP-Server gen-val/json-files/SLH-DSA-*-FIPS205
# (internalProjection.json).
ACVP_SRCS := $(filter-out test_slh_sign.c,$(filter %.c,$(SIGN_SRCS))) test_slh_acvp.c

acvp: test_slh_acvp
	$(PYTHON) acvp_vectors.py $(ACVP_DIR) > acvp_vectors.txt
	./test_slh_acvp acvp_vectors.txt

# The device's official vectors (known-answers): ACVP and the SHRINCS BIP.
official: test_shrincs
	test -f acvp_vectors.txt || $(PYTHON) acvp_vectors.py $(ACVP_DIR) > acvp_vectors.txt
	$(PYTHON) official_vectors.py acvp_vectors.txt "$$(./test_shrincs official)" \
		> ../bench/slh_secure_bench_official.h
	clang-format -i ../bench/slh_secure_bench_official.h

test_slh_acvp: $(ACVP_SRCS) ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) -o $@ $(ACVP_SRCS)

clean:
	rm -f test_slh_hash test_slh_sign test_slh_acvp test_shrincs test_secure_bench test_secure_bench_128s_shrincs test_secure_bench_all_but_128f acvp_vectors.txt ref.o ref_sign.o

# The build switches (slh_config.h, slh_hash_sha2_hw.c) on the secure
# entry point: every combination must give the same known answers.
SWITCHES := \
	"-DSLH_HW_GENERIC_N16=1" \
	"-DSLH_HW_C=0" \
	"-DSLH_HW_C=0 -DSLH_PROFILE_128S_SHRINCS" \
	"-DSLH_HW_C=0 -DSLH_PROFILE_ALL_BUT_128F" \
	"-DSLH_HW_C_ASM_RESTORE=0 -DSLH_HW_C_ASM_SEED=0" \
	"-DSLH_HW_TOPS16=1" \
	"-DSLH_WOTS_W256=1" \
	"-DSLH_PROFILE_128S_SHRINCS -DSLH_HW_ANY_N=1" \
	"-DSLH_PROFILE_128S_SHRINCS -DSLH_HW_TOPS16=1" \
	"-DSLH_PROFILE_128S_SHRINCS -DSLH_MAX_N=20 -DSLH_MAX_K=18 -DSLH_MAX_TREE_H=18 -DSLH_MAX_WOTS_LEN=53 -DSLH_HAVE_DRAFTS=1 -DSLH_HW_TOPS16=1" \
	"-DSLH_PROFILE_128S_SHRINCS -DSLH_MAX_D=22 -DSLH_MAX_K=33 -DSLH_HAVE_128F=1" \
	"-DSLH_PROFILE_ALL_BUT_128F -DSLH_MAX_K=24 -DSLH_HAVE_EIP8504=1 -DSLH_WOTS_W256=1" \
	"-DSLH_HW_CTX_EXACT=0" \
	"-DSLH_HW_CTX_EXACT=0 -DSLH_HW_C=0 -DSLH_PROFILE_128S_SHRINCS" \
	"-DSLH_HW_SEED_ZEROS=0 -DSLH_HW_CR_ONCE=0" \
	"-DSLH_HW_SEED_ZEROS=0 -DSLH_HW_C=0" \
	"-DSLH_HW_CTX_SELFCHECK_WIDE=1" \
	"-DSLH_HW_CTX_SELFCHECK_WIDE=1 -DSLH_HW_C=0 -DSLH_PROFILE_ALL_BUT_128F"

switches: $(SECURE_SRCS)
	@for sw in $(SWITCHES); do \
	  echo "== $$sw"; \
	  $(CC) $(CFLAGS) $$sw -o test_secure_bench_sw $(SECURE_SRCS) || exit 1; \
	  ./test_secure_bench_sw | tail -1 | grep -q "all ok" || exit 1; \
	  echo ok; \
	done; rm -f test_secure_bench_sw

.PHONY: test acvp official vectors profiles switches clean
