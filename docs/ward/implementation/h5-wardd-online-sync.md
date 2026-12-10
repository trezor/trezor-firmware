# H5 `wardd` Online Sync, Publication, and Recovery

**Depends on:** [H4](h4-ward-manager-service.md), [F7](f7-freshness.md),
[H3](h3-history-reconstruction.md)

## Architectural Overview

`wardd` is the untrusted host-side service bundled inside Trezor Suite that orchestrates
[F4](f4-chain-history.md), [F7](f7-freshness.md), and [F8](f8-rollback-batching.md) between the
Trezor, Evolu, and the WARD Manager (WM). Connect invokes `wardd` directly inside Suite, whereas
external HWI-based wallets reach `wardd` over its unix socket via the [WARD adapter](h1-wardd-host-adapter.md)
([WARD architecture](architecture.md)). `wardd` never decides what head the Trezor adopts; it
reconstructs verified tries, stores records before publication, and supplies proofs and chains.

### Core Invariants

- **Append-only Evolu store & stateless rebuild:** Transition rows (keyed by transition digest and
  bundling 1..8 sealed leaf changes + `K_auth` tag + WM signature) and WM attestation receipts are
  append-only. Every operation traces transitions back from target head and replays roots forward,
  ignoring malformed rows.
- **Store before publish:** Every transition row is durably committed to local Evolu before calling
  WM `advance`.
- **Unified device queue:** All pending edits live in the Trezor's `F6`/`F8.1` queue; lost races
  re-sync and re-flush from the device queue with zero stateless host retry tokens.

| Wallet / Network State | `wardd` Orchestration Route |
| --- | --- |
| `att.succ == stored_head` (`M == N`, incl. `0 == 0`) | Zero-link refresh (`F7.4`, no `K_auth` tag needed) |
| `att.pred == stored_head` or matches `pending_revert_tag` | Single-link adoption (`F7.4`) |
| `N_wm > M` and local Evolu builds `N_wm -> M` | Paged backwards chain walk (`F4.2`, newest first) |
| `N_wm > M` and Evolu lacks links in `M..N_wm` | Deliver live `att` (`ROUND_ATTESTED`), report explicit `missing_records(from, to)`—never send a bogus single-step adoption; offer `F8.4` Attested Revert on user request |
| WM unreachable | Report `wm_unreachable` (device keeps `M`); run cached catch-up **only** on explicit caller/UI action |
| Lost WM predecessor race (`conflict`) | Sync to winning WM head (reclaiming superseded device claims), then re-flush device queue (`F8.2`) |
| `WM_FORKED` (`N_wm >= M`, diverged roots) | Locate device branch by exact `(stored_counter, stored_root)` and serve two-branch LCA rejoin (`F8.5`) |
| `WM_BEHIND` (`N_wm < M` or `unregistered`; the device answers `wm_behind`) | Stream two-pass roll-forward (`F8.5`, enrolling `0 -> 0` first when `unregistered`) |

## H5.1–H5.3 Authoritative WM sync, pre-publish persistence, and interruption handling

- **Sync (`H5.1`):** Fetch WM `challenge` -> `start_sync` on Trezor -> `open_session` on WM (running
  initial `enrol` first only when `stored_counter == 0`). Persist the returned WM receipt and drive
  the matching route from the table above. Distinguish `wm_unavailable` (network/5xx/rate-limit)
  from `conflict` or `refusal`. Never auto-fallback to cached catch-up so users never
  mistake dated session reads for live state.
- **Store before publish (`H5.2`):** Verify Trezor built atop `wardd`'s rebuilt head, replay sealed
  changes to confirm `to_root`, write the Evolu row durably, call WM `advance`, store the WM
  acceptance receipt, and run a follow-up sync so the Trezor settles claims and adopts `N`.
- **Clean restart on interruption (`H5.3`):** On timeout or caller disconnect, drop the device round
  and release the per-wallet lock; subsequent calls open a fresh round and nonce from scratch.

## H5.4–H5.6 Batch flush, recovery coordination, and split status reporting

- **Queue flush & attested revert (`H5.4`):** Loop (`sync` -> `flush` 1..8 items serving proofs
  against running root -> `store & advance` -> `sync`) up to a bounded round cap until the device
  queue empties or defers. For an attested revert to buildable target `M` (e.g., Trezor at `8`, WM
  at `10`, Evolu missing `9..10`), open a live round (`ROUND_ATTESTED`), supply `M`'s cached WM
  receipt + `K_auth` link so Trezor authorizes WM step `10 -> 11` (`root_8`, moving wallet state
  `8 -> 11`), store/submit `10 -> 11`, and sync once more so Trezor A adopts `11` via
  `pending_revert_tag`.
- **Rejoin & two-pass roll-forward (`H5.5`):** Match the device's diverged branch in Evolu by exact
  `(stored_counter, stored_root)` (ignoring dead lost-race rows at the same counter with other
  roots) to find LCA `K`. For `WM_BEHIND`, stream Pass 1 (`start -> K` with WM receipts + `K -> stored_head`
  `K_auth` tail if `K < stored_counter`), then stream Pass 2 within the **same** active WM
  session (`H4.7`), submitting `enrol 0 -> 0` (if `unregistered`) followed by each re-signed step,
  then run a live sync.
- **Advisory vs. device-verified status (`H5.6`):** Report `host_view` (rebuilt head, newest WM
  receipt, `missing_records` range) strictly separate from `device_outcome` (adopted head, freshness,
  revert count, remaining queue). Never serve entries as current when `wardd` lags the WM head.

## Accepted MVP Limitations & Future Exploration

- **Relay replication window & interrupted unlanded rows (Accepted MVP Gap):** Waiting for Evolu
  relay acknowledgment before WM `advance`, or auto-resubmitting an interrupted local transition row
  without Trezor involvement, is not technically viable under Evolu's asynchronous push model and
  `wardd`'s session lifecycle. MVP accepts the late-writer window ([gaps.md](../gaps.md)); server-side
  relay/WM co-validation in Suite Sync remains an option for future exploration.