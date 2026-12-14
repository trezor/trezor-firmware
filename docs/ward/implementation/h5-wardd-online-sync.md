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
- **Device queue for offline changes:** Changes made offline live in the Trezor's `F6`/`F8.1`
  queue and are flushed again after a lost race. A live write (`WardSetEntry`, `WardDeleteEntry`)
  that loses a race is sent again after a sync with the retry token (`WardWriteRetry`) from its
  `WardLeafAck`.

| Wallet / Network State | `wardd` Orchestration Route |
| --- | --- |
| `att.succ == stored_head` (`M == N`, incl. `0 == 0`) | Zero-link refresh (`F7.4`, no `K_auth` tag needed) |
| `att.pred == stored_head`, or the revert the device approved in this session | Single-link adoption (`F7.4`) |
| `N_wm > M` and local Evolu builds `N_wm -> M` | Paged backwards chain walk (`F4.2`, newest first) |
| `N_wm > M` and Evolu lacks links in `M..N_wm` | Refuse the sync before asking the device to adopt (`internal`: the replica does not hold the link into the WM head)—never send a doomed adoption (an explicit `missing_records(from, to)` report is not implemented); offer `F8.4` Attested Revert on user request, in a round of its own (`WardSync`, then `WardRollback`) |
| WM unreachable | Report `wm_unavailable` (device keeps `M`); run cached catch-up **only** on explicit caller/UI action |
| Lost WM predecessor race (`wm_conflict`) | The caller syncs to the winning WM head (reclaiming superseded device claims), then sends a live write again with its retry token, or re-flushes the device queue (`F8.2`) |
| `WM_FORKED` (`N_wm >= M`, diverged roots) | Report `needs_rejoin`; on the caller's request, locate the device branch by exact `(stored_counter, stored_root)` and serve the two-branch LCA rejoin (`F8.5`) |
| `WM_BEHIND` (`N_wm < M`; the device answers `wm_behind`) | Roll forward in the same round (`F8.5`), then verify again; report `wm_behind` when nothing can be rolled forward. A wallet the WM does not know is enrolled only at genesis |

## H5.1–H5.3 Authoritative WM sync, pre-publish persistence, and interruption handling

- **Sync (`H5.1`):** Fetch WM `challenge` -> `start_sync` on Trezor -> `open_session` on WM (running
  initial `enrol` first only when `stored_counter == 0`). Persist the returned WM receipt and drive
  the matching route from the table above. Distinguish `wm_unavailable` (network/5xx/rate-limit)
  from `wm_conflict` or a refusal. Never auto-fallback to cached catch-up so users never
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
  at `10`, Evolu missing `9..10`), open a live round (`WardSync`; `WardRollback` carries the
  attestation), supply `M`'s cached WM receipt + `K_auth` link so Trezor authorizes WM step
  `10 -> 11` (`root_8`, moving wallet state `8 -> 11`), store/submit `10 -> 11`, and sync once more
  in the same session so Trezor A adopts `11` by the one verified link into it (its approval is
  kept for the session only).
- **Rejoin & roll-forward (`H5.5`):** Match the device's diverged branch in Evolu by exact
  `(stored_counter, stored_root)` (ignoring dead lost-race rows at the same counter with other
  roots) to find LCA `K`. For `WM_BEHIND`, one pass in the same round: feed the device the steps
  from the WM's attested head, oldest first, each with its kept WM receipt, in pages of 16
  (`WardRollForward`). Each page is anchored on a fresh attestation under the same round nonce, and
  its re-signed steps are submitted as ordinary advances before the next page. The device asks the user on the first
  page (no hold); the last page is `final`. Then verify again in the same round.
- **Advisory vs. device-verified status (`H5.6`):** Report `host_view` (rebuilt head, newest WM
  receipt, `missing_records` range) strictly separate from `device_outcome` (adopted head, freshness,
  revert count, remaining queue). Never serve entries as current when `wardd` lags the WM head.

## Accepted MVP Limitations & Future Exploration

- **Relay replication window & interrupted unlanded rows (Accepted MVP Gap):** Waiting for Evolu
  relay acknowledgment before WM `advance`, or auto-resubmitting an interrupted local transition row
  without Trezor involvement, is not technically viable under Evolu's asynchronous push model and
  `wardd`'s session lifecycle. MVP accepts the late-writer window ([gaps.md](../gaps.md)); server-side
  relay/WM co-validation in Suite Sync remains an option for future exploration.
