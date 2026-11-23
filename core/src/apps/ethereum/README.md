# Ethereum app: clear-signing calldata parsing

Clear signing ([ERC-7730](https://eips.ethereum.org/EIPS/eip-7730)) decodes a
transaction's calldata according to a *display format descriptor* (built-in in
`clear_signing_definitions.py`, or provided by the host as a signed blob) and
shows the decoded values to the user instead of a raw hex dump. This document
describes how `clear_signing.py` parses ABI-encoded calldata, and how the test
suite covers each encoding shape.

Reference: the
[Solidity ABI specification](https://docs.soliditylang.org/en/latest/abi-spec.html#formal-specification-of-the-encoding).

## The one rule: static vs dynamic

ABI encoding is aligned to the 256-bit EVM word (`_EVM_WORD_SIZE = 32` bytes):
every atomic value, offset, length prefix and head slot occupies exactly one
word. Every ABI type is either **static** or **dynamic**:

* `bytes`, `string`, any `T[]`, and any tuple with at least one dynamic field
  are dynamic; everything else (integers, `address`, `bool`, `bytesN`,
  leaf-only tuples of those) is static.
* A **static** value is encoded **in place**, occupying its full size.
* A **dynamic** value's head is a **single word** holding the offset of its
  body, relative to the start of the enclosing block (the top-level parameter
  block, an array's element area, or a tuple's body).

`ABIValue.parse()` implements this head rule once, for all types. Each
subclass only describes what its *body* looks like, in `parse_body()`:

| class         | ABI types            | `is_dynamic` | body layout                                            |
| ------------- | -------------------- | ------------ | ------------------------------------------------------ |
| `Atomic`      | `uintN`, `address`, `bool`, `bytes32`, ... | never | the one-word value itself             |
| `DynamicLeaf` | `bytes`, `string`    | always       | one-word **byte length**, then that many bytes         |
| `Array`       | `T[]`                | always       | one-word **element count**, then the elements' heads   |
| `Tuple`       | structs                    | iff any field is dynamic | the fields' heads, back to back  |

Note the two length prefixes mean different things: a `DynamicLeaf` counts
*bytes*, an `Array` counts *elements*.

### Consequences worth spelling out

* A **static tuple** has no length word and no offsets anywhere - it is just
  its field values concatenated (`32 × len(fields)` bytes).
* An array of a **static** element type (`uint256[]`, or
  `(address,address,uint256)[]`) encodes its elements **in place** after the
  count, at a stride of the element size. An array of a **dynamic** element
  type (`bytes[]`, `uint256[][]`, or an array of structs containing `bytes`)
  encodes one offset word per element, each relative to the start of the
  element area (right after the count).
* A dynamic struct inside an array is reached by dereferencing its element
  offset; the body found there is then laid out exactly like an in-place
  static struct, with its own dynamic-field offsets relative to the body
  start. ("Parse the body in place" is universal; only the head dereference
  depends on the type's dynamism.)
* Whether a tuple is dynamic is fully derivable from its fields.
  For tuples nested inside arrays, `ABIValue.from_proto` therefore *derives*
  the flag and ignores the wire descriptor's `is_dynamic` (which was
  historically ignored in that position anyway).

## Worked example

`TEST_PATHS_CALLDATA` (see `tests/device_tests/ethereum/test_definitions_request.py`)
calls the debug-only "paths" test descriptor `7e577e04` with parameters
`(uint256 amount, bytes packedPath, (address,address,uint256)[] swapData)`:

```text
selector 7e577e04
w0  0x00  ...001e8480   amount = 2000000            (static, in place)
w1  0x20  ...0060       offset of packedPath body   (dynamic -> offset head)
w2  0x40  ...00c0       offset of swapData body     (dynamic -> offset head)
          -- packedPath body (at 0x60, relative to block start 0x00) --
w3  0x60  ...0028       byte length = 40
w4  0x80  4444..5555    40 bytes of data...
w5  0xa0  5555..0000    ...zero-padded to a word boundary
          -- swapData body (at 0xc0) --
w6  0xc0  ...0002       element count = 2
w7  0xe0  ...6666       [0].sendingAssetId   ┐ element 0, in place
w8  0x100 ...7777       [0].receivingAssetId │ (static struct, no offset
w9  0x120 ...5b8d80     [0].fromAmount       ┘  heads, stride 96)
w10 0x140 ...8888       [1].sendingAssetId   ┐
w11 0x160 ...0000       [1].receivingAssetId │ element 1
w12 0x180 ...0de0b6...  [1].fromAmount       ┘
```

Had the struct contained a dynamic field (like LiFi's `swapData` structs with
`bytes callData`), words w7/w8 would instead be offsets relative to 0xe0, with
the two struct bodies following after the heads.

## Nested invocations (`calldata` fields)

A display field with `FORMATTER_CALLDATA` points at a dynamic `bytes` value
holding an **embedded function call** (a router/multicall/`execute()`-style
wrapper forwarding a call to another contract). Per ERC-7730 the formatter
carries these params, each either a path (`*_path`) or a constant (at most
one of the two), resolved in the context of the call holding the field:

| param      | sets the inner | default                                     |
|------------|----------------|---------------------------------------------|
| callee     | `@.to`         | required                                    |
| selector   | function       | the blob's first 4 bytes; if set, the blob is args-only |
| amount     | `@.value`      | unresolvable                                |
| spender    | `@.from`       | unresolvable                                |
| chain ID   | `@.chainId`    | the chain of the call holding the field     |

The resolved values form the subcall's `EmbeddedContainer`, which the inner
parse uses for its container paths.

`_expand_calldata_field` resolves a display format for `(chain ID, callee,
inner selector)` via `find_display_format` - built-ins, then a wire
definition request; the host-provided blob slot is skipped for nested lookups
since it holds the one format embedded for the *outer* call - and, on
success, runs the inner format's `parse_calldata` over the blob's body. The
subcall is **flattened** into the outer confirm screen as plain rows: a
`(Subcall) Provider` row (the inner format's `provider_name`, falling back to
the callee's `KNOWN_ADDRESSES` name, falling back to the callee
address), a `(Subcall) Intent` row, then the inner format's own fields with
`(Subcall) `-prefixed labels. There is no separate confirmation for the
subcall. The field's path resolves to one `bytes` blob, or to a `bytes[]`
array of subcalls labeled `(Subcall #1)`, ...; each param then resolves
either to one value shared by all subcalls, or (from a path) to a parallel
array of the same length.

**A subcall on another chain** (chain ID param differing from the current
call's chain) has its display format looked up on its own chain, and its
fields formatted with that chain's definitions. A `(Subcall) Network` row
names the chain (`Unknown (<chain ID>)` if the network is unknown), and
unknown tokens are tagged with it. Formatters read the chain of the call they
display via the `@.chainId` container path, never `msg.chain_id` directly,
so their `chainId` params and token lookups are relative to the subcall's
chain.

Rules that keep the nested parse honest:

* **Depth is capped at 1.** The inner parse runs with an `EmbeddedContainer`:
  a `calldata` field found *inside* a subcall degrades as below, with no
  tertiary lookup.
* **`@.to` is overridden to the callee.** Container paths in the inner format
  refer to the subcall, not the outer transaction - critically, the built-in
  ERC-20 `transfer`/`approve` formats resolve their token via
  `token_path=@.to`, which must be the callee (the token contract), never the
  outer `to` (the wrapper).
* **`@.from` and `@.value` are never guessed.** They resolve only when the
  outer descriptor sets the `spender` / `amount` params. Otherwise the
  subcall's `msg.sender` is ambiguous: it is the wrapper contract if the
  wrapper `CALL`s the callee, but the original signer if it `DELEGATECALL`s
  (self-multicall / `execute()`-style wrappers) - and the device cannot tell
  which from the transaction. Since `@.from` typically labels a beneficiary,
  guessing wrong would confidently display the wrong recipient. The
  forwarded `@.value` is decided by wrapper logic. An unset one raises and
  the subcall degrades as below. `spenderPath: @.from` forwards the signer's
  account label, the same as the outer `@.from` displays.
* **The response to a definition request is pinned to the request**: every
  candidate must pass `DisplayFormat.matches_call` (selector + binding
  context against the callee), so a validly-signed blob for a different
  function or contract cannot be substituted in.

Fallback ladder: if no inner display format is available (the "easy case" -
e.g. contract not supported), or the inner parse fails
(`ClearSigningFailed`/`DataError`), the subcall degrades to two rows - the
callee under `Subcall to`, and the raw hex blob under the field's own label -
and the outer transaction still clear-signs. Only a malformed `calldata`
field *definition* itself (a path that isn't `bytes`, a param of the wrong
type - a callee or spender that isn't an address, a selector that isn't 4
bytes, a negative amount, an invalid chain ID - or a param array not parallel
to the subcall array) fails the whole display format, falling back to blind
signing like any other malformed definition.

## Failure behavior

All parsing errors derive from `ClearSigningFailed`. `sign_tx` catches it and
falls back to **blind signing** - the transaction can still be signed, just
without the decoded display. Two implications:

* a descriptor/calldata mismatch degrades UX but does not brick signing;
* the signature-only fixtures (below) cannot distinguish the clear and blind
  paths, because the signature covers the raw transaction either way.

Calldata larger than the initial chunk (`MAX_DATA_STORED`) is never
clear-signed, for the same fallback-preserving reason. Zero-field tuples are
rejected at construction: they don't exist in Solidity, and a static tuple
with `head_size == 0` inside an array would defeat the heads bounds pre-check
(`array_length * 0`), letting an attacker-controlled length word drive an
unbounded parse loop. Rejecting them guarantees `head_size >= 32` for every
constructible type.

## Nesting limits

`ABIValue.from_proto` bounds two things on every root-to-leaf path of the
type tree: total recursion depth (`_MAX_ABI_NESTING`) and the number of
`Array` levels (`_MAX_NESTED_ARRAYS`). The array bound is the one that
matters for parse cost.

Array lengths come from calldata and element bodies can alias, so nested
arrays multiply; tuple fan-out is bounded by the definition. Nothing in the
encoding requires the offsets of a dynamic array's elements to be distinct,
so every element of an outer array may point at the same inner body. Take
`uint256[][]` as the only parameter:

```text
w0  0x00  ...0020       offset of outer array body
w1  0x20  ...0003       outer element count = 3
w2  0x40  ...0060       [0] -> 0x40 + 0x60 = 0xa0  ┐
w3  0x60  ...0060       [1] -> 0xa0                │ all three alias
w4  0x80  ...0060       [2] -> 0xa0                ┘ the same body
w5  0xa0  ...0003       inner element count = 3
w6  0xc0  ...0001
w7  0xe0  ...0002
w8  0x100 ...0003
```

9 words decode to `[[1,2,3],[1,2,3],[1,2,3]]`: 9 values, where an honest
encoding would have needed 17 words. With `N` outer and `M` inner elements
the calldata grows as `N + M` but the decoded output as `N × M`; each further
array level multiplies again. Within `_MAX_DATA_STORED` (6144 bytes, 192
words) that is ~190 values for one level, ~9,000 for two, and ~250,000 for
three - beyond what the device can hold in memory.

Tuples don't need the same treatment: a tuple's fan-out is its field count,
fixed by the definition, and when a dynamic tuple's body is aliased by many
array elements that multiplication is the array's, already counted. Arrays of
static elements can't alias at all - they are laid out in place, and the heads
bounds pre-check (`array_length × head_size`) keeps their element count within
the calldata size.
