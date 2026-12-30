# Host test of the hash backends, the HASH peripheral backend on a mock,
# and the WOTS leaf against vendored sphincsplus:
#   make -C core/embed/sec/slh/tests PYTHON=.venv/bin/python
ROOT := ../../../../..
CRYPTO := $(ROOT)/crypto
REF := $(ROOT)/vendor/sphincsplus/ref
SRCS := ../slh_hash.c ../bench/slh_bench_sha2.c ../bench/slh_bench_sha2_small.c \
	../slh_hash_keccak.c \
	../slh_hash_blake2.c ../slh_wots.c ../stm32u5/slh_hash_sha2_hw.c \
	../bench/slh_bench.c test_slh_hash.c mock_state.c \
	$(CRYPTO)/sha2.c $(CRYPTO)/sha3.c $(CRYPTO)/blake2s.c \
	$(CRYPTO)/blake2b.c $(CRYPTO)/memzero.c
REF_SRCS := ref_leaf.c $(REF)/address.c $(REF)/hash_sha2.c $(REF)/sha2.c \
	$(REF)/thash_sha2_simple.c $(REF)/utils.c $(REF)/utilsx1.c \
	$(REF)/wots.c $(REF)/wotsx1.c
CFLAGS := -std=gnu11 -O2 -Wall -Wextra -Werror -DSLH_TEST_HOOKS -I../inc -I.. -I. \
	-I$(CRYPTO) -DSLH_HASH_SHA2_HW=1 -DSLH_HW_MOCK -DSLH_HASH_SHA2_SMALL=1 \
	-DSLH_HAVE_BONSAI=1 -DSLH_HAVE_LEANSPHINCS128=1
# The removal check's builds (mutate.py): warnings not errors there.
MUTATE_CFLAGS ?=
CFLAGS += $(MUTATE_CFLAGS)
REF_CFLAGS := -std=gnu11 -O2 -I$(REF) -DPARAMS=sphincs-sha2-128s
SIGN_SRCS := $(filter-out test_slh_hash.c,$(SRCS)) ../slh_signer.c \
	test_slh_sign.c $(CRYPTO)/hmac.c $(CRYPTO)/options.h
SIGN_REF_SRCS := ref_sign.c $(REF)/address.c $(REF)/fors.c \
	$(REF)/hash_sha2.c $(REF)/merkle.c $(REF)/sha2.c $(REF)/sign.c \
	$(REF)/thash_sha2_simple.c $(REF)/utils.c $(REF)/utilsx1.c \
	$(REF)/wots.c $(REF)/wotsx1.c
PYTHON ?= python3

test: test_slh_hash test_slh_sign test_slh_sign_count test_slh_sign_store test_fault_store test_shrincs \
		test_slh_sign_per_step test_slh_sign_hash1 test_slh_sign_unitck \
		test_shrincs_only test_secure_bench profiles production
	./test_slh_hash | $(PYTHON) check_slh_hash.py
	./test_slh_sign
	./test_slh_sign_count fault
	./test_slh_sign_store store
	./test_fault_store
	./test_slh_sign_per_step fault
	./test_slh_sign_hash1 fault
	./test_slh_sign_unitck fault
	./test_shrincs
	./test_shrincs_only x
	./test_secure_bench

ref_sign.o: $(SIGN_REF_SRCS)
	$(CC) $(REF_CFLAGS) -r -nostdlib -o $@ $(SIGN_REF_SRCS)

test_slh_sign: $(SIGN_SRCS) ref_sign.o ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) -o $@ $(filter %.c,$(SIGN_SRCS)) ref_sign.o

# The Optiga store itself (slh_fault_store_optiga.c) against a model of the
# Optiga's counter and data object (fake_inc/: its runtime and commands).
test_fault_store: ../slh_fault_store_optiga.c test_fault_store.c fake_inc/sec/optiga_commands.h
	$(CC) $(CFLAGS) -DSLH_FAULT_STORE=1 -Ifake_inc -o $@ ../slh_fault_store_optiga.c test_fault_store.c

# SLH_FAULT_STORE=1: the count kept across reboots (a simulated store).
test_slh_sign_store: $(SIGN_SRCS) ref_sign.o ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) -DSLH_FAULT_STORE=1 -o $@ $(filter %.c,$(SIGN_SRCS)) \
		ref_sign.o

# SLH_COUNT_REFUSALS=1: every refusal of a started session counted.
test_slh_sign_count: $(SIGN_SRCS) ref_sign.o ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) -DSLH_COUNT_REFUSALS=1 -o $@ $(filter %.c,$(SIGN_SRCS)) \
		ref_sign.o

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
	$(CC) $(CFLAGS) -DSLH_HAVE_128S=0 -USLH_HAVE_BONSAI -USLH_HAVE_LEANSPHINCS128 \
		-DSLH_HAVE_LEANSPHINCS160=0 -o $@ $(SHRINCS_SRCS)

# The benchmark app's secure entry point; `vectors` regenerates its known
# answers (bench/slh_secure_bench_vectors.h; from the build with every set,
# SLH-DSA-*-128f too). The tests build Bonsai and leanSPHINCS-128 (CFLAGS),
# which builds leave out by default; the switches include those defaults.
SECURE_SRCS := $(filter-out test_slh_sign.c,$(filter %.c,$(SIGN_SRCS))) \
	../slh_shrincs.c ../slh_bonsai.c ../slh_leansphincs128.c ../slh_leansphincs160.c \
	../bench/slh_secure_bench.c fake_systimer.c test_secure_bench.c

test_secure_bench: $(SECURE_SRCS) ../inc/sec/slh_secure_bench.h \
		../bench/slh_secure_bench_vectors.h \
		../bench/slh_secure_bench_official.h
	$(CC) $(CFLAGS) -o $@ $(SECURE_SRCS)

# Adversarial call sequences against the secure entry.
test_steps_fuzz: $(filter-out test_secure_bench.c,$(SECURE_SRCS)) test_steps_fuzz.c
	$(CC) $(CFLAGS) -o $@ $(filter-out test_secure_bench.c,$(SECURE_SRCS)) test_steps_fuzz.c

vectors: test_secure_bench_blake2s
	./test_secure_bench_blake2s gen

# The secure entry point under secmon's profile (slh_config.h).
test_secure_bench_128s_shrincs: $(SECURE_SRCS)
	$(CC) $(CFLAGS) $(SECURE_PROFILE) \
		-o $@ $(filter-out ../slh_hash_keccak.c ../slh_hash_blake2.c,$(SECURE_SRCS))

# The signature recomputation (SLH_REDUNDANCY_SIGNATURE), buffered.
test_secure_bench_whole: $(SECURE_SRCS)
	$(CC) $(CFLAGS) -DSLH_REDUNDANCY=SLH_REDUNDANCY_SIGNATURE -o $@ $(SECURE_SRCS)

# The interleaved subtree recomputation (SLH_REDUNDANCY_INTERLEAVED).
test_secure_bench_per_step: $(SECURE_SRCS)
	$(CC) $(CFLAGS) -DSLH_REDUNDANCY=SLH_REDUNDANCY_INTERLEAVED -o $@ $(SECURE_SRCS)

test_slh_sign_per_step: $(SIGN_SRCS) ref_sign.o
	$(CC) $(CFLAGS) -DSLH_REDUNDANCY=SLH_REDUNDANCY_INTERLEAVED -o $@ $(filter %.c,$(SIGN_SRCS)) ref_sign.o

# The signature recomputation, its first pass hashed only
# (SLH_REDUNDANCY_SIGNATURE_HASHED).
test_secure_bench_hash1: $(SECURE_SRCS)
	$(CC) $(CFLAGS) -DSLH_REDUNDANCY=SLH_REDUNDANCY_SIGNATURE_HASHED -o $@ $(SECURE_SRCS)

test_slh_sign_hash1: $(SIGN_SRCS) ref_sign.o
	$(CC) $(CFLAGS) -DSLH_REDUNDANCY=SLH_REDUNDANCY_SIGNATURE_HASHED -o $@ $(filter %.c,$(SIGN_SRCS)) ref_sign.o

# The per-root recomputation (SLH_REDUNDANCY_PER_ROOT, the default).
test_secure_bench_unitck: $(SECURE_SRCS)
	$(CC) $(CFLAGS) -DSLH_REDUNDANCY=SLH_REDUNDANCY_PER_ROOT -o $@ $(SECURE_SRCS)

test_slh_sign_unitck: $(SIGN_SRCS) ref_sign.o
	$(CC) $(CFLAGS) -DSLH_REDUNDANCY=SLH_REDUNDANCY_PER_ROOT -o $@ $(filter %.c,$(SIGN_SRCS)) ref_sign.o

# The signature recomputation without verify: the passes compared only.
test_secure_bench_no_verify: $(SECURE_SRCS)
	$(CC) $(CFLAGS) -DSLH_REDUNDANCY=SLH_REDUNDANCY_SIGNATURE -DSLH_HAVE_VERIFY=0 -o $@ $(SECURE_SRCS)

profiles: test_secure_bench_128s_shrincs test_secure_bench_whole \
		test_secure_bench_hash1 test_secure_bench_unitck test_secure_bench_per_step \
		test_secure_bench_no_verify
	./test_secure_bench_128s_shrincs
	./test_secure_bench_per_step
	./test_secure_bench_whole
	./test_secure_bench_hash1
	./test_secure_bench_unitck
	./test_secure_bench_no_verify

# Official FIPS 205 vectors: ACVP_DIR holds keyGen.json, sigGen.json and
# sigVer.json from usnistgov/ACVP-Server gen-val/json-files/SLH-DSA-*-FIPS205
# (internalProjection.json). The 128s sets, then the 128f ones in a build
# with that set (test_slh_acvp_128f, below).
ACVP_SRCS := $(filter-out test_slh_sign.c,$(filter %.c,$(SIGN_SRCS))) test_slh_acvp.c

acvp: test_slh_acvp test_slh_acvp_128f
	$(PYTHON) acvp_vectors.py $(ACVP_DIR) > acvp_vectors.txt
	./test_slh_acvp acvp_vectors.txt
	./test_slh_acvp_128f acvp_vectors.txt 128f

# The device's official vectors (known-answers): ACVP, the SHRINCS BIP,
# ZIP 274, leanSPHINCS-128 and leanSPHINCS-160 (ACVP_DIR, BONSAI_KAT, LEANSPHINCS128_DIR,
# LEANSPHINCS160_DIR: fetch_vectors.sh).
official: test_shrincs
	test -f acvp_vectors.txt || $(PYTHON) acvp_vectors.py $(ACVP_DIR) > acvp_vectors.txt
	test -f bonsai_kat.txt || $(PYTHON) bonsai_vectors.py $(BONSAI_KAT) > bonsai_kat.txt
	test -f leansphincs128_vectors.txt || $(PYTHON) leansphincs128_vectors.py $(LEANSPHINCS128_DIR) > leansphincs128_vectors.txt
	test -f leansphincs160_vectors.txt || $(PYTHON) leansphincs160_vectors.py $(LEANSPHINCS160_DIR) > leansphincs160_vectors.txt
	$(PYTHON) official_vectors.py acvp_vectors.txt "$$(./test_shrincs official)" \
		bonsai_kat.txt leansphincs128_vectors.txt leansphincs160_vectors.txt > ../bench/slh_secure_bench_official.h
	clang-format -i ../bench/slh_secure_bench_official.h

# ZIP 274 (Bonsai) reference vectors: BONSAI_KAT is valargroup/bonsai's
# vectors/kat.json.
BONSAI_SRCS := $(filter-out test_slh_sign.c,$(filter %.c,$(SIGN_SRCS))) \
	../slh_bonsai.c test_bonsai.c

test_bonsai: $(BONSAI_SRCS) ../inc/sec/slh_bonsai.h ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) -o $@ $(BONSAI_SRCS)

bonsai: test_bonsai
	$(PYTHON) bonsai_vectors.py $(BONSAI_KAT) > bonsai_kat.txt
	./test_bonsai bonsai_kat.txt

# leanSPHINCS-128 (EIP-8504) vectors: LEANSPHINCS128_DIR is ethereum/EthLib's
# tests/cryptography/sphincs at the commit the EIP names (fetch_vectors.sh).
LEANSPHINCS128_SRCS := $(filter-out test_slh_sign.c,$(filter %.c,$(SIGN_SRCS))) \
	../slh_leansphincs128.c test_leansphincs128.c

test_leansphincs128: $(LEANSPHINCS128_SRCS) ../inc/sec/slh_leansphincs128.h ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) -o $@ $(LEANSPHINCS128_SRCS)

leansphincs128: test_leansphincs128
	$(PYTHON) leansphincs128_vectors.py $(LEANSPHINCS128_DIR) > leansphincs128_vectors.txt
	./test_leansphincs128 leansphincs128_vectors.txt

# SLH-DSA-SHA2-128-24 (NIST SP 800-230 ipd) against the vendored
# sphincsplus with the draft's parameters (ref_params/): long, about half
# an hour; not in `test`.
ref_sign_128_24.o: $(SIGN_REF_SRCS) ref_params/params/params-sphincs-sha2-128-24.h
	$(CC) -std=gnu11 -O2 -I$(REF) -Iref_params -DPARAMS=sphincs-sha2-128-24 \
		-r -nostdlib -o $@ $(SIGN_REF_SRCS)

P128_24_SRCS := $(filter-out test_slh_sign.c,$(filter %.c,$(SIGN_SRCS))) \
	test_128_24.c

test_128_24: $(P128_24_SRCS) ref_sign_128_24.o ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) -DSLH_HAVE_128_24=1 -DSLH_MAX_WOTS_LEN=68 -o $@ \
		$(P128_24_SRCS) ref_sign_128_24.o

# SLH-DSA-SHA2-128f (FIPS 205; SLH_HAVE_128F with the limits it needs, 22
# layers and 33 FORS trees: P128F): `make test128f`.
# - test_128f: against the vendored sphincsplus (sphincs-sha2-128f), keys,
#   signatures and verification each way, on every SHA-2 backend;
# - test_slh_sign_128f: every backend and signing mode (`128f`), and the
#   fault tests on the set (`fault`: 33 trees, the 64-bit set of FORS trees
#   done) in each redundancy mode: per unit (the default; with every
#   refusal counted too), per step, whole, pass-1 hash;
# - test_secure_bench_128f: the secure entry point with the set, in the
#   full profile and in secmon's.
# `make acvp` checks its NIST ACVP vectors (test_slh_acvp_128f).
P128F := -DSLH_HAVE_128F=1 -DSLH_MAX_D=22 -DSLH_MAX_K=33

ref_sign_128f.o: $(SIGN_REF_SRCS)
	$(CC) -std=gnu11 -O2 -I$(REF) -DPARAMS=sphincs-sha2-128f -r -nostdlib \
		-o $@ $(SIGN_REF_SRCS)

P128F_SRCS := $(filter-out test_slh_sign.c,$(filter %.c,$(SIGN_SRCS))) \
	test_128f.c

test_128f: $(P128F_SRCS) ref_sign_128f.o ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) $(P128F) -o $@ $(P128F_SRCS) ref_sign_128f.o

test_slh_sign_128f: $(SIGN_SRCS) ref_sign.o ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) $(P128F) -o $@ $(filter %.c,$(SIGN_SRCS)) ref_sign.o

test_slh_sign_128f_count: $(SIGN_SRCS) ref_sign.o ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) $(P128F) -DSLH_COUNT_REFUSALS=1 -o $@ \
		$(filter %.c,$(SIGN_SRCS)) ref_sign.o

test_slh_sign_128f_per_step: $(SIGN_SRCS) ref_sign.o ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) $(P128F) -DSLH_REDUNDANCY=SLH_REDUNDANCY_INTERLEAVED -o $@ \
		$(filter %.c,$(SIGN_SRCS)) ref_sign.o

test_slh_sign_128f_whole: $(SIGN_SRCS) ref_sign.o ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) $(P128F) -DSLH_REDUNDANCY=SLH_REDUNDANCY_SIGNATURE \
		-o $@ $(filter %.c,$(SIGN_SRCS)) ref_sign.o

test_slh_sign_128f_hash1: $(SIGN_SRCS) ref_sign.o ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) $(P128F) -DSLH_REDUNDANCY=SLH_REDUNDANCY_SIGNATURE_HASHED \
		-o $@ $(filter %.c,$(SIGN_SRCS)) ref_sign.o

test_secure_bench_128f: $(SECURE_SRCS) ../inc/sec/slh_secure_bench.h \
		../bench/slh_secure_bench_vectors.h \
		../bench/slh_secure_bench_official.h
	$(CC) $(CFLAGS) $(P128F) -o $@ $(SECURE_SRCS)

# secmon's profile with the set, as a firmware build turns it on.
test_secure_bench_128f_secmon: $(SECURE_SRCS)
	$(CC) $(CFLAGS) $(SECURE_PROFILE) $(P128F) -o $@ \
		$(filter-out ../slh_hash_keccak.c ../slh_hash_blake2.c,$(SECURE_SRCS))

test_slh_acvp_128f: $(ACVP_SRCS) ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) $(P128F) -o $@ $(ACVP_SRCS)

# Starknet L1's BLAKE2s instantiation (SLH_HASH_BLAKE2S; slh_hash_blake2s.c):
# SLH-BLAKE2s-128s, and with the 128f set SLH-BLAKE2s-128f. Hash level
# against hashlib (check_slh_hash.py), keys and signatures against
# slh_blake2s_ref.py's vectors (make blake2s_ref writes them), fast and
# small; the fault and step tests on the backend (FAULT_BACKEND) in each
# redundancy mode; the dispatcher's known answers.
B2S := -DSLH_HASH_BLAKE2S=1
B2S_REF := $(ROOT)/rust/trezor-slh/tests/data/blake2s_ref.txt
B2S_SRCS := $(filter-out test_slh_sign.c,$(filter %.c,$(SIGN_SRCS))) \
	test_blake2s.c

blake2s_ref:
	$(PYTHON) slh_blake2s_ref.py > $(B2S_REF)

test_slh_hash_blake2s: $(SRCS) ref.o ../slh_hash_blake2s.c
	$(CC) $(CFLAGS) $(B2S) -o $@ $(filter %.c,$(SRCS)) ref.o

test_slh_hash_blake2s_small: $(SRCS) ref.o ../slh_hash_blake2s.c
	$(CC) $(CFLAGS) $(B2S) -DSLH_SMALL=1 -o $@ $(filter %.c,$(SRCS)) ref.o

# The backend alone: 128s, no 128f, no Bonsai (and so no BLAKE2b used).
test_blake2s_128s: $(B2S_SRCS) ../slh_hash_blake2s.c
	$(CC) $(CFLAGS) $(B2S) -USLH_HAVE_BONSAI -o $@ $(B2S_SRCS)

test_blake2s: $(B2S_SRCS) ../slh_hash_blake2s.c
	$(CC) $(CFLAGS) $(B2S) $(P128F) -o $@ $(B2S_SRCS)

test_blake2s_small: $(B2S_SRCS) ../slh_hash_blake2s.c
	$(CC) $(CFLAGS) $(B2S) $(P128F) -DSLH_SMALL=1 -o $@ $(B2S_SRCS)

test_slh_sign_blake2s: $(SIGN_SRCS) ref_sign.o ../slh_hash_blake2s.c
	$(CC) $(CFLAGS) $(B2S) -o $@ $(filter %.c,$(SIGN_SRCS)) ref_sign.o

test_slh_sign_blake2s_128f: $(SIGN_SRCS) ref_sign.o ../slh_hash_blake2s.c
	$(CC) $(CFLAGS) $(B2S) $(P128F) -o $@ $(filter %.c,$(SIGN_SRCS)) ref_sign.o

test_slh_sign_blake2s_count: $(SIGN_SRCS) ref_sign.o ../slh_hash_blake2s.c
	$(CC) $(CFLAGS) $(B2S) $(P128F) -DSLH_COUNT_REFUSALS=1 -o $@ \
		$(filter %.c,$(SIGN_SRCS)) ref_sign.o

test_slh_sign_blake2s_per_step: $(SIGN_SRCS) ref_sign.o ../slh_hash_blake2s.c
	$(CC) $(CFLAGS) $(B2S) $(P128F) -DSLH_REDUNDANCY=SLH_REDUNDANCY_INTERLEAVED -o $@ \
		$(filter %.c,$(SIGN_SRCS)) ref_sign.o

test_slh_sign_blake2s_whole: $(SIGN_SRCS) ref_sign.o ../slh_hash_blake2s.c
	$(CC) $(CFLAGS) $(B2S) $(P128F) -DSLH_REDUNDANCY=SLH_REDUNDANCY_SIGNATURE -o $@ $(filter %.c,$(SIGN_SRCS)) ref_sign.o

test_slh_sign_blake2s_hash1: $(SIGN_SRCS) ref_sign.o ../slh_hash_blake2s.c
	$(CC) $(CFLAGS) $(B2S) $(P128F) -DSLH_REDUNDANCY=SLH_REDUNDANCY_SIGNATURE_HASHED -o $@ $(filter %.c,$(SIGN_SRCS)) ref_sign.o

test_slh_sign_blake2s_small: $(SIGN_SRCS) ref_sign.o ../slh_hash_blake2s.c
	$(CC) $(CFLAGS) $(B2S) -DSLH_SMALL=1 -o $@ $(filter %.c,$(SIGN_SRCS)) \
		ref_sign.o

test_secure_bench_blake2s: $(SECURE_SRCS) ../slh_hash_blake2s.c \
		../inc/sec/slh_secure_bench.h ../bench/slh_secure_bench_vectors.h
	$(CC) $(CFLAGS) $(B2S) $(P128F) $(SHA2HW) -o $@ $(SECURE_SRCS)

# The SHA-256 versions of Bonsai and leanSPHINCS-160 (SLH_HAVE_SHA2HW_SETS,
# benchmark builds): every SHA-2 backend, the HASH driver's n = 20 routines
# on the engine mock, against the known answers.
SHA2HW := -DSLH_HAVE_SHA2HW_SETS=1
test_secure_bench_sha2hw: $(SECURE_SRCS) ../inc/sec/slh_secure_bench.h \
		../bench/slh_secure_bench_vectors.h
	$(CC) $(CFLAGS) $(SHA2HW) -o $@ $(SECURE_SRCS)
	./test_secure_bench_sha2hw

# secmon's profile with the backend, as a firmware build turns it on, and
# the same small and without the 128f set.
test_secure_bench_blake2s_secmon: $(SECURE_SRCS) ../slh_hash_blake2s.c
	$(CC) $(CFLAGS) $(SECURE_PROFILE) $(B2S) $(P128F) -o $@ \
		$(filter-out ../slh_hash_keccak.c,$(SECURE_SRCS))

test_secure_bench_blake2s_small: $(SECURE_SRCS) ../slh_hash_blake2s.c
	$(CC) $(CFLAGS) $(SECURE_PROFILE) $(B2S) -DSLH_SMALL=1 -o $@ \
		$(filter-out ../slh_hash_keccak.c,$(SECURE_SRCS))

testblake2s: test_slh_hash_blake2s test_slh_hash_blake2s_small \
		test_blake2s_128s test_blake2s test_blake2s_small \
		test_slh_sign_blake2s test_slh_sign_blake2s_128f \
		test_slh_sign_blake2s_count test_slh_sign_blake2s_per_step \
		test_slh_sign_blake2s_whole test_slh_sign_blake2s_hash1 \
		test_slh_sign_blake2s_small test_secure_bench_blake2s test_secure_bench_sha2hw \
		test_secure_bench_blake2s_secmon test_secure_bench_blake2s_small
	./test_slh_hash_blake2s | $(PYTHON) check_slh_hash.py
	./test_slh_hash_blake2s_small | $(PYTHON) check_slh_hash.py
	./test_blake2s_128s $(B2S_REF)
	./test_blake2s $(B2S_REF)
	./test_blake2s_small $(B2S_REF)
	./test_slh_sign_blake2s 128s
	./test_slh_sign_blake2s_128f 128f
	./test_slh_sign_blake2s_small 128s
	./test_slh_sign_blake2s_count fault
	./test_slh_sign_blake2s_per_step fault
	./test_slh_sign_blake2s_whole fault
	./test_slh_sign_blake2s_hash1 fault
	./test_secure_bench_blake2s
	./test_secure_bench_blake2s_secmon
	./test_secure_bench_blake2s_small

test128f: test_128f test_slh_sign_128f test_slh_sign_128f_count \
		test_slh_sign_128f_per_step test_slh_sign_128f_whole \
		test_slh_sign_128f_hash1 test_secure_bench_128f \
		test_secure_bench_128f_secmon
	./test_128f
	./test_slh_sign_128f 128f
	./test_slh_sign_128f fault
	./test_slh_sign_128f_count fault
	./test_slh_sign_128f_per_step fault
	./test_slh_sign_128f_whole fault
	./test_slh_sign_128f_hash1 fault
	./test_secure_bench_128f
	./test_secure_bench_128f_secmon

# leanSPHINCS-160 (EIP-8141) vectors: LEANSPHINCS160_DIR holds ethereum/lean-sphincs's
# formal/Tests/Spec.lean and evm/test/LeanSphincs.t.sol at the commit the
# EIP pins (fetch_vectors.sh).
LEANSPHINCS160_SRCS := $(filter-out test_slh_sign.c,$(filter %.c,$(SIGN_SRCS))) \
	../slh_leansphincs160.c test_leansphincs160.c

test_leansphincs160: $(LEANSPHINCS160_SRCS) ../inc/sec/slh_leansphincs160.h ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) -o $@ $(LEANSPHINCS160_SRCS)

leansphincs160: test_leansphincs160
	$(PYTHON) leansphincs160_vectors.py $(LEANSPHINCS160_DIR) > leansphincs160_vectors.txt
	./test_leansphincs160 leansphincs160_vectors.txt

test_slh_acvp: $(ACVP_SRCS) ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) -o $@ $(ACVP_SRCS)

# Known answers for the Rust port (rust/trezor-slh/tests/data/xcheck.txt,
# compared by its tests/xcheck.rs), under the Rust crate's limits (WOTS keys
# of up to 68 chains), every scheme built. `rust_xcheck bench` times 128s
# and the schemes.
RUST_XCHECK_SRCS := $(filter-out test_slh_sign.c,$(filter %.c,$(SIGN_SRCS))) rust_xcheck.c
RUST_XCHECK_OUT := $(ROOT)/rust/trezor-slh/tests/data/xcheck.txt

rust_xcheck: $(RUST_XCHECK_SRCS) ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) -DSLH_MAX_WOTS_LEN=68 -o $@ $(RUST_XCHECK_SRCS) \
		../slh_shrincs.c ../slh_bonsai.c ../slh_leansphincs160.c ../slh_leansphincs128.c
	./rust_xcheck > $(RUST_XCHECK_OUT)

# The same for SLH-DSA-*-128f and the port's `p128f` (tests/data/
# xcheck_128f.txt): the C built with the set, its SHA-2 keys and signatures
# first compared with the vendored sphincsplus (sphincs-sha2-128f).
RUST_XCHECK_128F_OUT := $(ROOT)/rust/trezor-slh/tests/data/xcheck_128f.txt

rust_xcheck_128f: $(RUST_XCHECK_SRCS) ref_sign_128f.o ../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) $(P128F) -DSLH_MAX_WOTS_LEN=68 -o $@ $(RUST_XCHECK_SRCS) \
		../slh_shrincs.c ../slh_bonsai.c ../slh_leansphincs160.c ../slh_leansphincs128.c \
		ref_sign_128f.o
	./rust_xcheck_128f 128f > $(RUST_XCHECK_128F_OUT)

# The same for Starknet L1's BLAKE2s instantiation and the port's `blake2s`
# (tests/data/xcheck_blake2s.txt): both sets, the C built with the backend
# and SLH-DSA-*-128f.
RUST_XCHECK_BLAKE2S_OUT := $(ROOT)/rust/trezor-slh/tests/data/xcheck_blake2s.txt

rust_xcheck_blake2s: $(RUST_XCHECK_SRCS) ref_sign_128f.o ../slh_hash_blake2s.c \
		../inc/sec/slh_sign.h
	$(CC) $(CFLAGS) $(P128F) $(B2S) -DSLH_MAX_WOTS_LEN=68 -o $@ $(RUST_XCHECK_SRCS) \
		../slh_shrincs.c ../slh_bonsai.c ../slh_leansphincs160.c ../slh_leansphincs128.c \
		ref_sign_128f.o
	./rust_xcheck_blake2s blake2s > $(RUST_XCHECK_BLAKE2S_OUT)

# The Rust signer's benchmark variants through the C dispatcher (SLH_RUST),
# as secmon runs them: the glue (../../src/slh_rust.rs) built for the host
# (rust_glue/); SLH_DEFINES_SECURE picks its configuration as in firmware
# (SLH_SMALL=1: small).
RUST_GLUE := rust_glue/target/release/libslh_rust_glue.a

# The glue's trezor-slh selects by SLH_DEFINES_SECURE (its `defines`): the
# schemes of this C build, then the caller's (SLH_SMALL=1,
# SLH_HASH_SHA2_HW=0: rust-sha2 instead of rust-sha2-hw on the engine model).
RUST_GLUE_DEFINES := SLH_HAVE_BONSAI=1 SLH_HAVE_LEANSPHINCS160=1 SLH_HAVE_LEANSPHINCS128=1 $(SLH_DEFINES_SECURE)
rust_glue_lib:
	cd rust_glue && SLH_PROFILE_SECURE=full SLH_DEFINES_SECURE="$(RUST_GLUE_DEFINES)" cargo build --release -q --target-dir target

test_secure_bench_rust: $(SECURE_SRCS) rust_glue_lib
	$(CC) $(CFLAGS) -DSLH_RUST=1 -o $@ $(SECURE_SRCS) ../slh_rust_prims.c $(RUST_GLUE) -lpthread -ldl -lm
	./test_secure_bench_rust

# The same with SLH-DSA-*-128f in both signers (the defines a firmware build
# gives: the switch and the limits).
RUST_GLUE_128F := $(RUST_GLUE_DEFINES) SLH_HAVE_128F=1 SLH_MAX_D=22 SLH_MAX_K=33

test_secure_bench_rust_128f: $(SECURE_SRCS)
	cd rust_glue && SLH_PROFILE_SECURE=full SLH_DEFINES_SECURE="$(RUST_GLUE_128F)" cargo build --release -q --target-dir target-128f
	$(CC) $(CFLAGS) $(P128F) -DSLH_RUST=1 -o $@ $(SECURE_SRCS) ../slh_rust_prims.c rust_glue/target-128f/release/libslh_rust_glue.a -lpthread -ldl -lm
	./test_secure_bench_rust_128f

# Starknet L1's BLAKE2s in both signers through the dispatcher (the define a
# firmware build gives, with SLH-DSA-*-128f).
RUST_GLUE_BLAKE2S := $(RUST_GLUE_128F) SLH_HASH_BLAKE2S=1

test_secure_bench_rust_blake2s: $(SECURE_SRCS)
	cd rust_glue && SLH_PROFILE_SECURE=full SLH_DEFINES_SECURE="$(RUST_GLUE_BLAKE2S)" cargo build --release -q --target-dir target-blake2s
	$(CC) $(CFLAGS) $(P128F) $(B2S) -DSLH_RUST=1 -o $@ $(SECURE_SRCS) ../slh_rust_prims.c rust_glue/target-blake2s/release/libslh_rust_glue.a -lpthread -ldl -lm
	./test_secure_bench_rust_blake2s

# Bonsai's and leanSPHINCS-160's trees on SHA-256 in both signers
# (SLH_HAVE_SHA2HW_SETS): the Rust sets' known answers as the C's.
test_secure_bench_rust_sha2hw: $(SECURE_SRCS)
	cd rust_glue && SLH_PROFILE_SECURE=full SLH_DEFINES_SECURE="$(RUST_GLUE_DEFINES) SLH_HAVE_SHA2HW_SETS=1" cargo build --release -q --target-dir target-sha2hw
	$(CC) $(CFLAGS) $(SHA2HW) -DSLH_RUST=1 -o $@ $(SECURE_SRCS) ../slh_rust_prims.c rust_glue/target-sha2hw/release/libslh_rust_glue.a -lpthread -ldl -lm
	./test_secure_bench_rust_sha2hw

# SLH-DSA-SHAKE-128s on the Rust signer (SLH_RUST_SHAKE=1; the glue's
# slh_rust_shake as sec's): the variant rust-shake through the dispatcher.
test_secure_bench_rust_shake: $(SECURE_SRCS)
	cd rust_glue && SLH_PROFILE_SECURE=full SLH_DEFINES_SECURE="$(RUST_GLUE_DEFINES) SLH_RUST_SHAKE=1" cargo build --release -q --features slh_rust_shake --target-dir target-shake
	$(CC) $(CFLAGS) -DSLH_RUST=1 -DSLH_RUST_SHAKE=1 -o $@ $(SECURE_SRCS) ../slh_rust_prims.c rust_glue/target-shake/release/libslh_rust_glue.a -lpthread -ldl -lm
	./test_secure_bench_rust_shake

# The Rust signer's WOTS-key routine on the HASH peripheral as a secmon has
# it, in Unicorn (hw_wots_unicorn.py): its chain ends against the scheme, and
# no secret word left on the stack. ELF: a T3W1 secmon with the Rust signer
# on the HASH backend (the workflow's rust_hw_wots job builds one).
UV ?= uv
ELF ?= $(ROOT)/core/build/artifacts/T3W1/secmon.elf
hw_wots_unicorn:
	$(UV) run --no-project --with 'unicorn>=2.1,<2.2' --with pyelftools python -I hw_wots_unicorn.py $(ELF)

# The secure benchmark's stack scrub against what the C and the Rust signer
# leave on secmon's stack (stack_scrub_unicorn.py): keygen, a signature, a
# redundant one in steps and verification, the deepest stack of each, and
# no byte of theirs left below the entry afterwards. ELF as above.
# Any model's signer world (ELF=<its secmon.elf, kernel.elf or firmware.elf>):
# both signers on that world's stack, an overflow of it reported
# (SCRUB_ARGS, e.g. --ops keygen,redundant,verify).
stack_scrub_unicorn:
	$(UV) run --no-project --with 'unicorn>=2.1,<2.2' --with pyelftools python -I stack_scrub_unicorn.py $(ELF) $(SCRUB_ARGS)

# The single-glitch attack on the per-unit check, replayed on the compiled
# T3W1 secmon with the copy check and the masked release removed in turn
# (fisim/demo_glitch_release.py; optional, by hand). DEMO_ARGS=--build builds
# the three images; or --elf control=... --elf copy-off=... --elf
# copy-mask-off=... with images built otherwise; --sweep adds the full
# single-glitch sweep of each.
demo_glitch_release:
	$(UV) run --no-project --with 'unicorn>=2.1,<2.2' --with pyelftools python -I fisim/demo_glitch_release.py $(DEMO_ARGS)

# Attacks on a whole signature, replayed on the compiled T3W1 secmon with
# and without the countermeasure (demo_attacks_unicorn.py; optional, by
# hand): DEMO=r-twice or decode-twice; DEMO_ARGS=--build builds the two
# images, or --on <secmon.elf> --off <secmon.elf>.
demo_attacks:
	$(UV) run --no-project --with 'unicorn>=2.1,<2.2' --with pyelftools python -I demo_attacks_unicorn.py $(DEMO) $(DEMO_ARGS)

# What one redundant signature costs in the image (cost_unicorn.py):
# instructions and HASH blocks, per variant:params. ELF as above, e.g.
# COST_ARGS="3:0 11:0" for 128s on the C and the Rust signer.
cost_unicorn:
	$(UV) run --no-project --with 'unicorn>=2.1,<2.2' --with pyelftools python -I cost_unicorn.py $(ELF) $(COST_ARGS)

# The countermeasures removed one at a time, on a scratch copy of the
# sources: which removals the host fault tests notice (mutate.py;
# SIGNER=c or rust, MUTATE_ARGS e.g. --max-minutes 60, --since <ref>, --gate:
# CI gates on it).
SIGNER ?= c
mutants:
	$(PYTHON) mutate.py --signer $(SIGNER) $(MUTATE_ARGS)

clean:
	rm -f test_slh_hash_blake2s test_slh_hash_blake2s_small test_blake2s_128s test_blake2s test_blake2s_small test_slh_sign_blake2s test_slh_sign_blake2s_128f test_slh_sign_blake2s_count test_slh_sign_blake2s_per_step test_slh_sign_blake2s_whole test_slh_sign_blake2s_hash1 test_slh_sign_blake2s_small test_secure_bench_blake2s test_secure_bench_blake2s_secmon test_secure_bench_blake2s_small rust_xcheck_blake2s test_secure_bench_rust_blake2s test_secure_bench_rust_sha2hw
	rm -f test_fault_store rust_xcheck rust_xcheck_128f test_secure_bench_rust_shake test_secure_bench_rust_128f test_secure_bench_rust test_slh_production slip27_keygen slip28_vectors.json slip28_vectors.md tip899_sign tip899_vectors.json tip899_vectors.md tip899_vectors.txt test_slh_hash test_slh_sign test_slh_sign_count test_slh_sign_store test_slh_acvp test_slh_acvp_128f test_128f ref_sign_128f.o test_slh_sign_128f test_slh_sign_128f_count test_slh_sign_128f_per_step test_slh_sign_128f_whole test_slh_sign_128f_hash1 test_secure_bench_128f test_secure_bench_128f_secmon test_shrincs test_secure_bench test_secure_bench_128s_shrincs test_secure_bench_whole test_secure_bench_hash1 test_slh_sign_hash1 test_secure_bench_unitck test_slh_sign_unitck test_secure_bench_per_step test_slh_sign_per_step test_secure_bench_no_verify test_steps_fuzz test_bonsai test_leansphincs128 test_leansphincs160 test_128_24 ref_sign_128_24.o bonsai_kat.txt leansphincs128_vectors.txt leansphincs160_vectors.txt acvp_vectors.txt starknet_l1_vectors.txt ref.o ref_sign.o
	rm -rf shuffle_fault_out

# The build switches (slh_config.h, slh_hash_sha2_hw.c) on the secure
# entry point: every combination must give the same known answers.
# secmon's profile, without the schemes CFLAGS turns on for the tests.
SECURE_PROFILE := -DSLH_PROFILE_128S_SHRINCS -USLH_HAVE_BONSAI -USLH_HAVE_LEANSPHINCS128
SWITCHES := \
	"-USLH_HAVE_BONSAI -USLH_HAVE_LEANSPHINCS128" \
	"$(SECURE_PROFILE)" \
	"$(SECURE_PROFILE) -DSLH_REDUNDANCY=SLH_REDUNDANCY_INTERLEAVED" \
	"$(SECURE_PROFILE) -DSLH_REDUNDANCY=SLH_REDUNDANCY_SIGNATURE" \
	"-DSLH_RANDOM_DELAYS=1" \
	"-DSLH_COUNT_REFUSALS=1" \
	"$(SECURE_PROFILE) -DSLH_COUNT_REFUSALS=1" \
	"$(SECURE_PROFILE) -DSLH_FAULT_STORE=1" \
	"-DSLH_SHUFFLE_LEAVES=0" \
	"-DSLH_SHUFFLE_CHAINS=0" \
	"-DSLH_RANDOM_DELAYS=1 -DSLH_REDUNDANCY=SLH_REDUNDANCY_INTERLEAVED" \
	"-DSLH_HAVE_VERIFY=0 -DSLH_REDUNDANCY=SLH_REDUNDANCY_SIGNATURE" \
	"$(SECURE_PROFILE) -DSLH_REDUNDANCY=SLH_REDUNDANCY_SIGNATURE_HASHED" \
	"$(SECURE_PROFILE) -DSLH_REDUNDANCY=SLH_REDUNDANCY_PER_ROOT" \
	"$(SECURE_PROFILE) -DSLH_MAX_N=20 -DSLH_MAX_K=18 -DSLH_MAX_TREE_H=18 -DSLH_MAX_WOTS_LEN=53 -DSLH_HAVE_BONSAI=1" \
	"-DSLH_SMALL=1" \
	"-DSLH_PROGRESS_BY_WORK=0" \
	"-DSLH_HARDEN_INFECT=0" \
	"-DSLH_HARDEN_COUNTS=0" \
	"-DSLH_HARDEN_COPY=0" \
	"-DSLH_HARDEN_POISON=0" \
	"-DSLH_HARDEN_LOCKOUT=0" \
	"-DSLH_DECODE_TWICE=0" \
	"-DSLH_WOTSC_FIRST=0" \
	"-DSLH_MEMORY_CHECK=0" \
	"-DSLH_MASK_OUTPUT=0" \
	"-DSLH_R_TWICE=0" \
	"-DSLH_R_THRICE=0" \
	"-DSLH_TREE_RECHECK=0" \
	"-DSLH_SHUFFLE_SUBTREES=0" \
	"-DSLH_SHUFFLE_LEAVES=0 -DSLH_SHUFFLE_SUBTREES=0" \
	"$(SECURE_PROFILE) -DSLH_SMALL=1" \
	"-DSLH_HAVE_REDUNDANT=0"

switches: $(SECURE_SRCS)
	@for sw in $(SWITCHES); do \
	  echo "== $$sw"; \
	  $(CC) $(CFLAGS) $$sw -o test_secure_bench_sw $(SECURE_SRCS) || exit 1; \
	  ./test_secure_bench_sw | tail -1 | grep -q "all ok" || exit 1; \
	  echo ok; \
	done; rm -f test_secure_bench_sw

# A production build (PRODUCTION=1) signs redundantly only (slh_config.h):
# single-pass signing is refused, and a production build that turns
# SLH_REQUIRE_REDUNDANT or SLH_HAVE_REDUNDANT off does not compile.
PROD_SRCS := $(filter-out test_slh_sign.c,$(filter %.c,$(SIGN_SRCS))) \
	test_slh_production.c
test_slh_production: $(PROD_SRCS) ../inc/sec/slh_config.h
	$(CC) $(CFLAGS) -DPRODUCTION=1 -o $@ $(PROD_SRCS)

production: test_slh_production
	./test_slh_production
	@for sw in -DSLH_REQUIRE_REDUNDANT=0 -DSLH_HAVE_REDUNDANT=0; do \
	  $(CC) $(CFLAGS) -DPRODUCTION=1 $$sw -fsyntax-only ../slh_signer.c 2>&1 \
	    | grep -q "sign redundantly only" || { echo "PRODUCTION=1 $$sw: built"; exit 1; }; \
	  echo "PRODUCTION=1 $$sw: refused at build time, ok"; \
	done
	@$(CC) $(CFLAGS) -DPRODUCTION=1 -Ifake_inc -fsyntax-only ../bench/slh_secure_bench.c 2>&1 \
	  | grep -q "not for production builds" || { echo "PRODUCTION=1 with the benchmark interface: built"; exit 1; }
	@echo "PRODUCTION=1 with the benchmark interface: refused at build time, ok"

# The Rust signer's half (trezor-slh's `production`, from sec's): a
# production build with redundancy, or require-redundant, off does not
# compile; its tests run in switches.sh (`production`).
PROD_RUST := cargo check --quiet --no-default-features
production_rust:
	@cd $(ROOT)/rust/trezor-slh && $(PROD_RUST) --features sha2,redundant,production && \
	  echo "production with redundant: builds, ok"
	@cd $(ROOT)/rust/trezor-slh && $(PROD_RUST) --features sha2,production 2>&1 \
	  | grep -q "sign redundantly only" || { echo "production without redundant: built"; exit 1; }
	@echo "production without redundant: refused at build time, ok"
	@cd $(ROOT)/rust/trezor-slh && SLH_DEFINES_SECURE="SLH_REQUIRE_REDUNDANT=0" $(PROD_RUST) \
	  --features sha2,redundant,defines,production 2>&1 | grep -q "sign redundantly only" \
	  || { echo "production with SLH_REQUIRE_REDUNDANT=0: built"; exit 1; }
	@echo "production with SLH_REQUIRE_REDUNDANT=0: refused at build time, ok"

# SLIP 27 / SLIP 28 test vectors (slip28_vectors.py), public keys by this
# framework's key generation, into slip28_vectors.json and .md;
# SLIP27_VECTORS="<vectors.json> ..." also checks published SLIP 27 vectors.
# A group of its own, the Starknet L1 account keys (starknet-l1's wallet
# key derivation, SLH-DSA-SHA2-128s and -128f: the key generation is built
# with SLH_HAVE_128F); STARKNET_L1_VECTORS=<wallet_key_derivation_vectors.json>
# (fetch_vectors.sh) also checks that project's vectors, from the mnemonic
# to the public key.
slip27_keygen: $(filter-out test_slh_sign.c,$(filter %.c,$(SIGN_SRCS))) \
		../slh_shrincs.c ../slh_bonsai.c ../slh_leansphincs160.c ../slh_leansphincs128.c \
		slip27_keygen.c
	$(CC) $(CFLAGS) $(P128F) $(B2S) -o $@ $(filter %.c,$^)

# TRON TIP-899 test vectors (tip899_vectors.py): SLH-DSA-SHA2-128s, the set
# TIP-899 gives to transactions (wallets); pure FIPS 205 with an empty
# context, deterministic; checked against the vendored sphincsplus.
tip899_sign: $(filter-out test_slh_sign.c,$(filter %.c,$(SIGN_SRCS))) ref_sign.o tip899_sign.c
	$(CC) $(CFLAGS) -o $@ $(filter %.c,$^) ref_sign.o

tip899: tip899_sign
	$(PYTHON) tip899_vectors.py --markdown tip899_vectors.md --lines tip899_vectors.txt > tip899_vectors.json

slip28: slip27_keygen
	$(PYTHON) slip28_vectors.py --markdown slip28_vectors.md \
		$(foreach v,$(SLIP27_VECTORS),--check-slip27 $(v)) \
		$(foreach v,$(STARKNET_L1_VECTORS),--check-starknet-l1 $(v)) > slip28_vectors.json

# starknet-l1's own FIPS 205 known answers (its crates/ledger_core/vectors:
# a subset of NIST ACVP for SLH-DSA-SHAKE-128s and -128f, which its SLH-DSA
# code is tested with), through the ACVP test: key generation, signing
# (internal and pure, deterministic) and verification. STARKNET_L1_DIR is
# fetch_vectors.sh's <dir>/starknet_l1.
starknet_l1: test_slh_acvp_128f
	$(PYTHON) starknet_l1_vectors.py $(STARKNET_L1_DIR) > starknet_l1_vectors.txt
	./test_slh_acvp_128f starknet_l1_vectors.txt

.PHONY: starknet_l1 testblake2s blake2s_ref rust_xcheck_blake2s test_secure_bench_rust_blake2s \
	test_secure_bench_rust_sha2hw
.PHONY: test_fault_store_run mutants hw_wots_unicorn stack_scrub_unicorn cost_unicorn demo_glitch_release demo_attacks test_secure_bench_rust_shake test_secure_bench_rust_128f test test128f slip28 tip899 acvp bonsai leansphincs128 leansphincs160 official vectors profiles switches clean rust_xcheck rust_xcheck_128f rust_glue_lib test_secure_bench_rust production production_rust

# The shuffles against the same fault at the same pass-relative offset in
# both redundant computations (test_slh_shuffle_fault.c): a binary per
# build below, each run with every fault model on SF_TRIALS offsets;
# binaries and logs in SF_OUT, the table by shuffle_fault_report.py:
#   make -C core/embed/sec/slh/tests -j8 shuffle_fault
SF_OUT ?= shuffle_fault_out
SF_TRIALS ?= 1000
SF_SEED ?= 1
SF_MODELS ?= flip skip chain
SF_SRCS := $(filter-out test_slh_sign.c,$(filter %.c,$(SIGN_SRCS))) test_slh_shuffle_fault.c
SF_NOSHUF := -DSLH_SHUFFLE_FORS=0 -DSLH_SHUFFLE_WOTS=0 -DSLH_SHUFFLE_LEAVES=0 -DSLH_SHUFFLE_CHAINS=0 -DSLH_SHUFFLE_SUBTREES=0
SF_U := -DSLH_REDUNDANCY=SLH_REDUNDANCY_PER_ROOT
SF_W := -DSLH_REDUNDANCY=SLH_REDUNDANCY_SIGNATURE
SF_P := -DSLH_REDUNDANCY=SLH_REDUNDANCY_INTERLEAVED
SF_NOVER := -DSLH_HAVE_VERIFY=0
SF_DELAYS := -DSLH_RANDOM_DELAYS=1
SF_unit := $(SF_U)
SF_unit_noshuf := $(SF_U) $(SF_NOSHUF)
SF_unit_nofors := $(SF_U) -DSLH_SHUFFLE_FORS=0
SF_unit_nowots := $(SF_U) -DSLH_SHUFFLE_WOTS=0
SF_unit_noleaves := $(SF_U) -DSLH_SHUFFLE_LEAVES=0
SF_unit_nochains := $(SF_U) -DSLH_SHUFFLE_CHAINS=0
SF_unit_nosubtrees := $(SF_U) -DSLH_SHUFFLE_SUBTREES=0
SF_unit_norecheck := $(SF_U) -DSLH_TREE_RECHECK=0
SF_unit_nover := $(SF_U) $(SF_NOVER)
SF_unit_nover_noshuf := $(SF_U) $(SF_NOVER) $(SF_NOSHUF)
SF_whole := $(SF_W)
SF_whole_noshuf := $(SF_W) $(SF_NOSHUF)
SF_whole_nover := $(SF_W) $(SF_NOVER)
SF_whole_nover_noshuf := $(SF_W) $(SF_NOVER) $(SF_NOSHUF)
SF_step := $(SF_P)
SF_step_noshuf := $(SF_P) $(SF_NOSHUF)
SF_step_nover := $(SF_P) $(SF_NOVER)
SF_step_nover_noshuf := $(SF_P) $(SF_NOVER) $(SF_NOSHUF)
SF_unit_delays := $(SF_U) $(SF_NOSHUF) $(SF_DELAYS)
SF_whole_nover_delays := $(SF_W) $(SF_NOVER) $(SF_NOSHUF) $(SF_DELAYS)
SF_step_delays := $(SF_P) $(SF_NOSHUF) $(SF_DELAYS)
SF_BUILDS ?= unit unit_noshuf unit_nofors unit_nowots unit_noleaves \
	unit_nochains unit_nosubtrees unit_norecheck unit_nover \
	unit_nover_noshuf whole whole_noshuf whole_nover \
	whole_nover_noshuf step step_noshuf step_nover step_nover_noshuf \
	unit_delays whole_nover_delays step_delays

# slh_verify of the default build, renamed: the check for builds without it.
$(SF_OUT)/bin/sf_ref_verify.o: $(filter %.c,$(SF_SRCS))
	@mkdir -p $(SF_OUT)/bin
	$(CC) $(CFLAGS) -c -o $(SF_OUT)/bin/sf_ref_signer.o ../slh_signer.c
	objcopy --redefine-sym slh_verify=ref_slh_verify -G ref_slh_verify \
		$(SF_OUT)/bin/sf_ref_signer.o $@

$(SF_OUT)/bin/test_slh_shuffle_fault_%: $(SF_SRCS) $(SF_OUT)/bin/sf_ref_verify.o
	$(CC) $(CFLAGS) $(SF_$*) -o $@ $(filter %.c,$(SF_SRCS)) $(SF_OUT)/bin/sf_ref_verify.o

define SF_RUN
$(SF_OUT)/$(1).$(2).log: $(SF_OUT)/bin/test_slh_shuffle_fault_$(1)
	$$< $(2) $(SF_TRIALS) $(SF_SEED) > $$@.tmp && mv $$@.tmp $$@
endef
$(foreach b,$(SF_BUILDS),$(foreach m,$(SF_MODELS),$(eval $(call SF_RUN,$(b),$(m)))))

# Stratified: offsets drawn only in one place of the pass (the rare ones a
# uniform draw seldom hits), builds without random delays.
SF_STRAT_TRIALS ?= 300
SF_STRAT_BUILDS ?= unit unit_noshuf unit_nosubtrees unit_norecheck whole \
	whole_noshuf whole_nover whole_nover_noshuf step step_noshuf
SF_STRAT_MODELS ?= flip skip
SF_PLACES ?= fors wots_sig T_len node digest fors_T
define SF_STRAT
$(SF_OUT)/strat/$(1).$(2).$(3).log: $(SF_OUT)/bin/test_slh_shuffle_fault_$(1)
	@mkdir -p $(SF_OUT)/strat
	$$< $(2) $(SF_STRAT_TRIALS) $(SF_SEED) $(3) > $$@.tmp && mv $$@.tmp $$@
endef
$(foreach b,$(SF_STRAT_BUILDS),$(foreach m,$(SF_STRAT_MODELS),$(foreach c,$(SF_PLACES),$(eval $(call SF_STRAT,$(b),$(m),$(c))))))

shuffle_fault_bins: $(foreach b,$(SF_BUILDS),$(SF_OUT)/bin/test_slh_shuffle_fault_$(b))

shuffle_fault: $(foreach b,$(SF_BUILDS),$(foreach m,$(SF_MODELS),$(SF_OUT)/$(b).$(m).log)) \
		$(foreach b,$(SF_STRAT_BUILDS),$(foreach m,$(SF_STRAT_MODELS),$(foreach c,$(SF_PLACES),$(SF_OUT)/strat/$(b).$(m).$(c).log)))
	$(PYTHON) shuffle_fault_report.py $(SF_OUT)

.PHONY: shuffle_fault shuffle_fault_bins
