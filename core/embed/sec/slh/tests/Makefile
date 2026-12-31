# Host test of the benchmark's entry point (../bench/slh_secure_bench.c) over
# the Rust signer's glue (../../src/slh_rust.rs, built for the host in
# rust_glue/; SLH_DEFINES_SECURE picks its configuration as in firmware
# builds):
#   make -C core/embed/sec/slh/tests
ROOT := ../../../../..
CRYPTO := $(ROOT)/crypto
CFLAGS := -std=gnu11 -O2 -Wall -Wextra -Werror -DSLH_TEST_HOOKS -DSLH_RUST=1 \
	-I../inc -I.. -I. -I$(CRYPTO)
SRCS := ../bench/slh_secure_bench.c ../slh_rust_prims.c ../slh_keccak.c \
	fake_systimer.c test_secure_bench.c $(CRYPTO)/sha2.c $(CRYPTO)/sha3.c \
	$(CRYPTO)/blake2s.c $(CRYPTO)/blake2b.c $(CRYPTO)/hmac.c $(CRYPTO)/memzero.c
# Every scheme (the firmware's default profile has 128s and SHRINCS).
GLUE_DEFINES := SLH_HAVE_BONSAI=1 SLH_HAVE_LEANSPHINCS160=1 $(SLH_DEFINES_SECURE)
# The glue built with the defines $(1).
GLUE = cd rust_glue && SLH_PROFILE_SECURE=full SLH_DEFINES_SECURE="$(1)" cargo build --release -q

test: test_secure_bench test_secure_bench_sw test_secure_bench_shake production_rust

test_secure_bench: $(SRCS)
	$(call GLUE,$(GLUE_DEFINES)) --target-dir target
	$(CC) $(CFLAGS) -o $@ $(SRCS) rust_glue/target/release/libslh_rust_glue.a -lpthread -ldl -lm
	./$@

# SHA-2 in software (rust-sha2) instead of the HASH peripheral backend on
# its engine model (rust-sha2-hw).
test_secure_bench_sw: $(SRCS)
	$(call GLUE,$(GLUE_DEFINES) SLH_HASH_SHA2_HW=0) --target-dir target-sw
	$(CC) $(CFLAGS) -o $@ $(SRCS) rust_glue/target-sw/release/libslh_rust_glue.a -lpthread -ldl -lm
	./$@

# SLH-DSA-SHAKE-128s too (SLH_RUST_SHAKE=1; the glue's slh_rust_shake as
# sec's), and the Keccak variants on each permutation the host has
# (SLH_KECCAK_RUNTIME=1: trezor-crypto's).
test_secure_bench_shake: $(SRCS)
	$(call GLUE,$(GLUE_DEFINES) SLH_RUST_SHAKE=1) --features slh_rust_shake --target-dir target-shake
	$(CC) $(CFLAGS) -DSLH_KECCAK_RUNTIME=1 -o $@ $(SRCS) rust_glue/target-shake/release/libslh_rust_glue.a -lpthread -ldl -lm
	./$@

# The production rule of the signer (rust/trezor-slh's `production`, from
# sec's): a production build signs redundantly only, one with the redundant
# computation, its requirement or any other countermeasure off does not
# compile, and the benchmark interface refuses a production build.
PROD_RUST := cargo check --quiet --no-default-features
PROD_CMS := r-twice r-thrice decode-twice memory-check
production_rust:
	@cd $(ROOT)/rust/trezor-slh && $(PROD_RUST) \
	  --features sha2,redundant,r-twice,r-thrice,decode-twice,memory-check,production && \
	  echo "production with every countermeasure: builds, ok"
	@for cm in $(PROD_CMS); do \
	  feats=sha2,redundant,production; \
	  for o in $(PROD_CMS); do [ $$o = $$cm ] || feats=$$feats,$$o; done; \
	  (cd $(ROOT)/rust/trezor-slh && $(PROD_RUST) --features $$feats 2>&1) \
	    | grep -q "keep every countermeasure" || { echo "production without $$cm: built"; exit 1; }; \
	  echo "production without $$cm: refused at build time, ok"; \
	done
	@cd $(ROOT)/rust/trezor-slh && $(PROD_RUST) --features sha2,production 2>&1 \
	  | grep -q "sign redundantly only" || { echo "production without redundant: built"; exit 1; }
	@echo "production without redundant: refused at build time, ok"
	@cd $(ROOT)/rust/trezor-slh && SLH_DEFINES_SECURE="SLH_REQUIRE_REDUNDANT=0" $(PROD_RUST) \
	  --features sha2,redundant,defines,production 2>&1 | grep -q "sign redundantly only" \
	  || { echo "production with SLH_REQUIRE_REDUNDANT=0: built"; exit 1; }
	@echo "production with SLH_REQUIRE_REDUNDANT=0: refused at build time, ok"
	@$(CC) $(CFLAGS) -DPRODUCTION=1 -fsyntax-only ../bench/slh_secure_bench.c 2>&1 \
	  | grep -q "not for production builds" || { echo "PRODUCTION=1 with the benchmark interface: built"; exit 1; }
	@echo "PRODUCTION=1 with the benchmark interface: refused at build time, ok"

# The signer's WOTS-key routine on the HASH peripheral as a secmon has it,
# in Unicorn (hw_wots_unicorn.py): its chain ends against the scheme, and no
# secret word left on the stack. ELF: a secmon (or a kernel that signs) on
# the HASH backend.
UV ?= uv
ELF ?= $(ROOT)/core/build/artifacts/T3W1/secmon.elf
UNICORN := $(UV) run --no-project --with 'unicorn>=2.1,<2.2' --with pyelftools python -I
hw_wots_unicorn:
	$(UNICORN) hw_wots_unicorn.py $(ELF)

# The benchmark's stack scrub against what the signer leaves on its world's
# stack (stack_scrub_unicorn.py): keygen, a signature, a redundant one in
# steps and verification, the deepest stack of each, and no byte of theirs
# left below the entry afterwards. Any model's signer world (ELF=<its
# secmon.elf, kernel.elf or firmware.elf>; SCRUB_ARGS, e.g. --ops
# keygen,redundant,verify).
stack_scrub_unicorn:
	$(UNICORN) stack_scrub_unicorn.py $(ELF) $(SCRUB_ARGS)

# What one redundant signature costs in the image (cost_unicorn.py):
# instructions and HASH blocks, per variant:params, e.g. COST_ARGS="1:0" for
# 128s on the HASH backend.
cost_unicorn:
	$(UNICORN) cost_unicorn.py $(ELF) $(COST_ARGS)

clean:
	rm -f test_secure_bench test_secure_bench_sw test_secure_bench_shake
	rm -rf rust_glue/target rust_glue/target-sw rust_glue/target-shake

.PHONY: test test_secure_bench test_secure_bench_sw test_secure_bench_shake production_rust \
	hw_wots_unicorn stack_scrub_unicorn cost_unicorn clean
