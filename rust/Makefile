EXTRA_CRATES ?=
# trezor-client needs running emulator for test, handled in core.yml
CRATES_TEST = trezor-thp trezor-tjpgdec trezor-ward ${EXTRA_CRATES}
CRATES = ${CRATES_TEST} trezor-client

DOC_DIR ?= $(abspath ../docs/rustdoc)
TARGET_DIR ?= $(abspath ./target)

.PHONY: check audit doc

check: clippy test audit

style:
	@for D in $(CRATES); do ( \
		echo "[STYLE $$D]"; \
		cd $$D; \
		cargo fmt \
	); done

style_check:
	@set -e; for D in $(CRATES); do ( \
		echo "[STYLE_CHECK $$D]"; \
		cd $$D; \
		cargo fmt -- --check \
	); done

clippy:
	@set -e; for D in $(CRATES); do ( \
		echo "[CLIPPY $$D]"; \
		cd $$D; \
		cargo clippy \
	); done

test:
	@set -e; for D in $(CRATES_TEST); do ( \
		echo "[TEST $$D]"; \
		cd $$D; \
		cargo test \
	); done

audit:
	@set -e; for D in $(CRATES); do ( \
		echo "[AUDIT $$D]"; \
		cd $$D; \
		cargo audit --deny warnings \
	); done

docs:
	@set -e; for D in $(CRATES); do ( \
		echo "[DOC $$D]"; \
		cd $$D; \
		RUSTDOCFLAGS="-Zunstable-options --enable-index-page" \
			cargo doc --no-deps --all-features --target-dir $(TARGET_DIR) \
	); done
	mkdir -p "$(DOC_DIR)"
	cp -r "$(TARGET_DIR)/doc/." "$(DOC_DIR)"
	@echo
	@echo "DOCS: file://$(DOC_DIR)/index.html"
	@echo

doc: docs
