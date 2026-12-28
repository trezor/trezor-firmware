# Generates the bootloader's nanopb code from the common message definitions.
#
# allowlist/<name>.options selects what the bootloader gets from
# common/protob/<name>.proto, see its header. The output in pb/ is
# committed; `make gen` regenerates it and `make gen_check` verifies it
# (tools/build_protobuf).

.PHONY: all clean

COMMON := ../../../../../common/protob
PROTOS := messages messages-common messages-management messages-bootloader \
	messages-debug
# where the .pb.c and .pb.h files go
OUT ?= pb

# Scratch space for the descriptors and the output before it is checked
GEN := .gen

# An allowlist entry that matches nothing means a message or field was
# renamed or removed in common/protob. nanopb would silently leave it out,
# so stop instead; the output is only copied to $(OUT) when generation
# succeeds. options.proto only declares extensions the bootloader never uses.
all:
	@rm -rf .gen
	@mkdir -p $(GEN)/out
	@for p in $(PROTOS); do \
		protoc -I$(COMMON) -o $(GEN)/$$p.pb $(COMMON)/$$p.proto || exit 1; \
	done
	@nanopb_generator $(PROTOS:%=$(GEN)/%.pb) -I allowlist -x options.proto \
		-T -D $(GEN)/out -s "mangle_names:M_FLATTEN" > $(GEN)/log 2>&1 \
		|| { cat $(GEN)/log; exit 1; }
	@if grep -q "did not match" $(GEN)/log; then \
		grep "did not match" $(GEN)/log; \
		echo "error: the allowlist entries above no longer match common/protob"; \
		exit 1; \
	fi
	@cp $(GEN)/out/* $(OUT)/
	@rm -rf .gen

clean:
	rm -rf .gen
	rm -f $(PROTOS:%=$(OUT)/%.pb.c) $(PROTOS:%=$(OUT)/%.pb.h)
