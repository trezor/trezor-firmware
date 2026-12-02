# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

## [2.13.2] (16th December 2026)

### Added
- Ethereum: Clear signing THORChain (incl. Swapkit swaps in Trezor Suite), ENS, CoW Swap, and many other dApps.

### Changed
- Lowered the maximum auto-lock delay to 149 hours.  [#8304]
- Show an eye icon in the passphrase input as a hint that holding it reveals the passphrase.  [#8311]

### Removed
- Remove NEM and EOS support.  [#7969]
- Ethereum: MetaMask delegation contract removed from the EIP-7702 allowlist (experimental feature).  [#8205]
- Remove Tezos support.  [#8292]
- Remove Groestlcoin support.  [#8293]
- Remove SmartCash support.  [#8295]

### Fixed
- Fix a crash when a USB host sends unexpected data in the status stage of a control transfer.  [#8166]
- Fixed a crash on every boot after setting the auto-lock delay to its maximum value.  [#8304]
- Solana: Accept sysvar accounts loaded from address lookup tables, except in Stake program instructions.  [#8364]
- Solana, Ethereum, Stellar: Show a timestamp before year 1970 or after year 9999 as a note with the number instead of an incorrect date.

### Security
- Cardano: Issue the address MAC only for addresses fully controlled by the wallet.
- Cardano: Reject network IDs that do not fit into the address header.
- Disable multisig change detection for per-node derivation paths.
- Disallow spending non-BTC coins from Bitcoin derivation paths.
- Don't display XPUB with mismatched curve.
- Fix parts of a text with a carriage return not being displayed.
- Hardened USB endpoint reception handling.
- Hardened handling of PINs passed to the kernel and secure monitor.
- Hardened handling of output lengths returned by the kernel and secure monitor.
- Hardened input checks in the graphics driver.
- Hardened the secure monitor's peripheral configuration.
- SLIP-24: Invalidate address MACs issued by earlier firmware versions.
- Show the code point of characters that cannot be displayed.
- Solana: Always show the allocated account in System Program Allocate instructions.
- Solana: Show a path warning for non-standard derivation paths when safety checks are disabled.
- Stricter verification of bootloader updates.
- Hardened device attestation signing.

## [2.13.1] (18th November 2026)

### Added
- Solana: Allow skipping the review of transactions with unknown instructions to avoid host timeouts.  [#7918]
- Solana: Add support for v1 transactions.  [#8055]
- Ethereum: Show names of well known addresses.  [#8089]

### Removed
- Remove Omni support.  [#7968]

### Fixed
- Cardano: Use CIP-0129 to encode DRep credentials.  [#6192]
- Cardano: Support change outputs in SLIP-24 payment requests.  [#7216]

### Security
- Fix characters above U+FFFF being displayed as unrelated characters.
- Solana: Fixed priority fee calculation for transactions without an explicit compute unit limit.
- Solana: Reject instructions whose sysvar account slot holds a different account or a lookup-table reference.
- Warn on xpub export for paths shorter than 2 levels and for SLIP-15, SLIP-16 and BIP-85 paths.

## [2.13.0] (21st October 2026)

### Added
- Stellar: Support Protocol 27 delegated authentication.  [#7311]
- Stellar: Support creating contracts.  [#7313]
- Stellar: Added definitions for Centrifuge SEP-41 token contracts.  [#7869]
- Enable Tropic firmware update.  [#7929]
- Ethereum: Improved clear signing support.  [#7984]
- Solana: Confirm non-zero space allocation when creating an account.

### Changed
- Increase maximum passphrase length to 128 bytes.  [#4084]
- Allow going back and changing previous selections during multishare backup creation, and remove the option to interrupt the flow from the checklist and number input screens.  [#7823]

### Fixed
- Ripple: Destination tag 0 no longer omitted in payment requests.  [#6969]
- Don't warn about unknown derivation path when exporting valid xpubs.  [#7691]
- Allow signing messages with multisig keys and exportable account nodes.  [#7717]
- Check the correctness of thresholds in Advanced Shamir backup to prevent unfinished backup state.  [#7754]
- Fix future timestamp formatting.  [#7850]

### Security
- Monero: Reject a payment ID that is not 8 or 32 bytes before displaying it.  [#97]
- Monero: Always confirm the payment ID that will be included in the signed transaction.  [#97]
- Cardano: Ask for the level of details when a simple transaction contains a script data hash.
- Cardano: Ask for the level of details when an output of a simple transaction contains a datum or a reference script.
- Solana: Always show the assigned account and new owner program in System Program Assign instructions.
- Solana: Ask user for confirmation of optional instruction parameters that were previously hidden, e.g. when unsetting a token authority.
- Solana: Confirm foreign base account when creating an account.
- Solana: Fixed misleading account labels in Token program instructions.
- Solana: Show trailing account references with their actual flags instead of presenting them as multisig signers.
- Solana: Warn about a possible transfer hook in Token-2022 Transfer Checked instructions with trailing accounts.
- Stellar: Fix the asset used as the price unit when confirming DEX offers.

## [2.12.5] (16th September 2026)

### Added
- Tron: Support for Resource delegation.  [#7100]
- Stellar: Show SEP-41 `transfer` and `approve` invocations of Stellar Asset Contracts as token operations.  [#7310]
- Stellar: Show SEP-41 `transfer` and `approve` invocations of trusted token contracts as token operations.  [#7652]

### Fixed
- Show "not registered" message instead of a registration prompt when Firefox sends its dummy U2F register request.  [#3331]
- Ethereum: Fix SLIP-24 payment request for ERC-20 tokens.  [#7140]
- Don't fail FIDO interaction if keepalive message is blocked.  [#7487]
- Monero: fix change address validation being skipped on sweep transactions.  [#7544]
- Ethereum: Add derivation path to public key layout.  [#7582]
- Show the group threshold and individual groups thresholds in Advanced Shamir backup.  [#7678]

### Security
- Ethereum: Native token transfer blocked for SLIP-24 swaps.
- Ethereum: Native token transfer blocked for staking operations.
- Solana: Ask user for confirmation of stake lockup settings, which were previously hidden.
- Solana: Fixed token transfer showing the lookup-table address for ALT-referenced mint and owner accounts.
- Stellar: allow viewing network in signing flows.
- Stellar: display signer weight when confirming Set options operation.

## [2.12.4] (19th August 2026)

### Added
- Ethereum: Add experimental support for EIP-7702 authorization/revocation.  [#6394]
- Ethereum: Clear-sign WETH wrap (deposit) and unwrap (withdraw) transactions.  [#7252]
- Ethereum: Support calldata digest confirmation using ERC-8213.  [#7315]
- Solana: add support for off-chain message signing (OCMS) v1.  [#7053]
- Stablecoin yielding: Add Trezor Steakhouse WETH Prime vault.  [#7083]
- Stellar: Enable signing Soroban smart contract transactions (containing StellarInvokeHostFunctionOp).  [#3471]
- Stellar: Support signing Soroban authorization entries.  [#7312]

### Changed
- Switch to optimized THP implementation.  [#6442]

### Removed
- Solana: remove support for off-chain message signing (OCMS) v0.  [#7053]

### Fixed
- Tron: add `chunkify` support to SignTx address confirmation.  [#6730]
- Fix host disconnection handling.  [#7388]

## [2.12.3] (24th July 2026)

## [2.12.2] (22nd July 2026)

### Added
- Ethereum: Improved clear signing support.  [#6733]
- Tron: Claim voting rewards.  [#7101]

### Fixed
- Solana: Allow chunkified addresses.  [#3446]
- Fix menu closing after change of settings.  [#6211]
- Avoid failing backup flow on I/O errors.  [#6348]
- Close FIDO2 error popup after 4 seconds.  [#6984]
- Solana: Show program id instead of 'unsupported program' label.  [#7065]
- Fix device menu refresh.  [#7202]

### Security
- Discard low-order keys in THP Code Entry pairing.
- Ask user for confirmation of some previously hidden Solana instruction parameters.
- Solana: Fixed token transfer recipient for ALT addresses.
- Fix external input misidentification in bitcoin signing.
- Reject new external outputs in bitcoin replacement transactions.

## [2.12.1] (17th June 2026)

### Added
- Added support for `AccountDelete` transaction in Ripple.  [#6370]
- Support for Solana off-chain message signing (OCMS) v0.  [#6759]
- Added MCU device attestation with ML-DSA-44.  [#6807]
- Added Tap to Wake setting in device menu.  [#6900]

### Changed
- Solana System Program's Transfer instruction now allows multisig.  [#6843]

### Fixed
- Improved Tron TRX transfer flow.  [#6520]
- Improve Stellar confirmations flows.  [#6709]

## [2.12.0] (21st May 2026)

### Added
- Added UI flows for some ERC-4626 vault interactions.  [#6435]
- Prolonged minimal auto-suspend time during backup and recovery to 2 minutes.  [#6567]
- Introduced font kerning.  [#6620]

### Changed
- Improved EVM address chunking.  [#6601]
- Made cancel option consistent across screens.  [#6707]

### Fixed
- Updated translations in Cardano flow.  [#5723]
- Re-introduced initial blob confirmation layout for Ethereum.  [#6597]
- Truncated device name on BLE pairing.  [#6710]
- Fixed out-of-memory failure when confirming large input data.  [#6780]

### Security
- Cached confirmed EIP-712 domain.
- Fixed Solana ALT recipient account parsing.
- Fixed bug in Solana account type identification.

## [2.11.1] (22nd April 2026)

### Added
- Add clear signing support for select swap functions from Uniswap.  [#69]
- Support receive-side THP ACK piggybacking.  [#6202]
- Support WebAuthn credentials' pagination.  [#6349]
- Improved information on the Homescreen.  [#6501]
- Added support for `VoteWitnessContract` in Tron.  [#6524]

### Fixed
- Avoid THP deadlock over USB.  [#6506]
- Improved scrolling experience in longer menus.  [#6551]
- Fix device menu refresh on BLE-related events.  [#6589]

## [2.11.0] (18th March 2026)

### Added
- Adding TRON support for TRX and other TRC-20 tokens, smart contracts, and Stake 2.0.  [#5358]

### Changed
- Updated libtropic to version 3.0.0.  [#6247]
- Allow ETH staking operations regardless of source.  [#6358]
- Avoid backup workflow cancellation.  [#6483]

### Removed
- Deprecate uploading language blob during firmware update.  [#6103]

### Fixed
- Solana: allow optional program reference for SetComputeUnitLimit.  [#6048]
- Fix crash for ETH Approve calls containing ERC-8021 data.  [#6321]
- Fix 'Connected Trezor is used by another application' bug.  [#6448]

### Security
- Confirm all data during Ethereum transaction hashing.
- Fixed bug in multisig verification.

## [2.10.0] (21st January 2026)

### Added
- Reset Tropic and retry command when alarm mode is detected.  [#6104]
- Introduce wear leveling of mac-and-destroy slots in Tropic.  [#6136]
- Added version build number to Features message.  [#6225]

### Changed
- Update Regulatory screen in the device menu.  [#6281]

### Fixed
- Allow loading translations with different BUILD_VERSION.  [#6228]
- Change bootscreen homebar text to 'Unlock'.  [#6257]
- Fixed address chunkification in certain cases.  [#6279]

### Security
- Fixed side-channel vulnerability in BIP-39 mnemonic processing.

## [2.9.6] (10th December 2025)

### Fixed
- Fixed Stellar Amount and Bitcoin lock time font.  [#6109]
- Make sure to increment THP `seq_bit`.  [#6138]
- Don't stall THP handling during PIN unlock.  [#6145]
- Fixed external tamper trigger clearing.  [#6186]

## [2.9.5] (28th November 2025)

### Fixed
- Fixed tamper RSOD not showing.  [#6165]

## [2.9.4] (19th November 2025)

### Added
- Show an explicit warning when `ButtonRequest` ACK is delayed.  [#5884]
- Show warning on Ripple destination tag missing.  [#5931]
- Use LED effect for BLE pairing.  [#6076]

### Changed
- Deprecate ETH Holesky testnet and use Hoodi testnet instead.  [#5942]

### Fixed
- Erase BLE bonds too after entering wipe code.  [#5939]
- Restart BLE advertising after re-enabling BLE.  [#5952]
- Fix false "NO USB CONNECTION" warning on the home screen.  [#5980]
- Fix homescreen LED blinking.  [#5990]
- Improve speed of translations upload over bluetooth.  [#5995]
- Adjust random part of BLE device name during pairing.  [#6019]
- Synchronize LED and background in tutorial.  [#6022]
- Restart bluetooth on reboot from device menu.  [#6023]
- Removed warning screen for some non-ERC20 contract calls.  [#6032]
- Removed "More info" menu item from screens that don't have more info.  [#6053]
- Fixed touch issue causing stuck hold-to-confirm buttons.  [#6075]
- Reduce +/- buttons' size to allow more text to fit.  [#6096]
- Add missing `get_serial_number` handler.  [#6100]

## [2.9.3] (21st October 2025)

### Added
- Support using both Tropic and Optiga to protect PIN.  [#5845]
- Added support for Bluetooth toggling in the Device menu.  [#5911]
- Support device unlocking during THP handshake.  [#5922]
- Allow exporting device serial number.  [#5928]

### Changed
- Moved app name from the connection button to the Host Info screen.  [#5870]

### Fixed
- Cache THP host info also during credential-based pairing.  [#5867]
- Fix incorrect chunkified address rendering.  [#5882]
- Exit pairing screen when already paired host connects.  [#5897]

[#69]: https://github.com/trezor/trezor-firmware/pull/69
[#97]: https://github.com/trezor/trezor-firmware/pull/97
[#3331]: https://github.com/trezor/trezor-firmware/pull/3331
[#3446]: https://github.com/trezor/trezor-firmware/pull/3446
[#3471]: https://github.com/trezor/trezor-firmware/pull/3471
[#4084]: https://github.com/trezor/trezor-firmware/pull/4084
[#5358]: https://github.com/trezor/trezor-firmware/pull/5358
[#5723]: https://github.com/trezor/trezor-firmware/pull/5723
[#5845]: https://github.com/trezor/trezor-firmware/pull/5845
[#5867]: https://github.com/trezor/trezor-firmware/pull/5867
[#5870]: https://github.com/trezor/trezor-firmware/pull/5870
[#5882]: https://github.com/trezor/trezor-firmware/pull/5882
[#5884]: https://github.com/trezor/trezor-firmware/pull/5884
[#5897]: https://github.com/trezor/trezor-firmware/pull/5897
[#5911]: https://github.com/trezor/trezor-firmware/pull/5911
[#5922]: https://github.com/trezor/trezor-firmware/pull/5922
[#5928]: https://github.com/trezor/trezor-firmware/pull/5928
[#5931]: https://github.com/trezor/trezor-firmware/pull/5931
[#5939]: https://github.com/trezor/trezor-firmware/pull/5939
[#5942]: https://github.com/trezor/trezor-firmware/pull/5942
[#5952]: https://github.com/trezor/trezor-firmware/pull/5952
[#5980]: https://github.com/trezor/trezor-firmware/pull/5980
[#5990]: https://github.com/trezor/trezor-firmware/pull/5990
[#5995]: https://github.com/trezor/trezor-firmware/pull/5995
[#6019]: https://github.com/trezor/trezor-firmware/pull/6019
[#6022]: https://github.com/trezor/trezor-firmware/pull/6022
[#6023]: https://github.com/trezor/trezor-firmware/pull/6023
[#6032]: https://github.com/trezor/trezor-firmware/pull/6032
[#6048]: https://github.com/trezor/trezor-firmware/pull/6048
[#6053]: https://github.com/trezor/trezor-firmware/pull/6053
[#6075]: https://github.com/trezor/trezor-firmware/pull/6075
[#6076]: https://github.com/trezor/trezor-firmware/pull/6076
[#6096]: https://github.com/trezor/trezor-firmware/pull/6096
[#6100]: https://github.com/trezor/trezor-firmware/pull/6100
[#6103]: https://github.com/trezor/trezor-firmware/pull/6103
[#6104]: https://github.com/trezor/trezor-firmware/pull/6104
[#6109]: https://github.com/trezor/trezor-firmware/pull/6109
[#6136]: https://github.com/trezor/trezor-firmware/pull/6136
[#6138]: https://github.com/trezor/trezor-firmware/pull/6138
[#6145]: https://github.com/trezor/trezor-firmware/pull/6145
[#6165]: https://github.com/trezor/trezor-firmware/pull/6165
[#6186]: https://github.com/trezor/trezor-firmware/pull/6186
[#6192]: https://github.com/trezor/trezor-firmware/pull/6192
[#6202]: https://github.com/trezor/trezor-firmware/pull/6202
[#6211]: https://github.com/trezor/trezor-firmware/pull/6211
[#6225]: https://github.com/trezor/trezor-firmware/pull/6225
[#6228]: https://github.com/trezor/trezor-firmware/pull/6228
[#6247]: https://github.com/trezor/trezor-firmware/pull/6247
[#6257]: https://github.com/trezor/trezor-firmware/pull/6257
[#6279]: https://github.com/trezor/trezor-firmware/pull/6279
[#6281]: https://github.com/trezor/trezor-firmware/pull/6281
[#6321]: https://github.com/trezor/trezor-firmware/pull/6321
[#6348]: https://github.com/trezor/trezor-firmware/pull/6348
[#6349]: https://github.com/trezor/trezor-firmware/pull/6349
[#6358]: https://github.com/trezor/trezor-firmware/pull/6358
[#6370]: https://github.com/trezor/trezor-firmware/pull/6370
[#6394]: https://github.com/trezor/trezor-firmware/pull/6394
[#6435]: https://github.com/trezor/trezor-firmware/pull/6435
[#6442]: https://github.com/trezor/trezor-firmware/pull/6442
[#6448]: https://github.com/trezor/trezor-firmware/pull/6448
[#6483]: https://github.com/trezor/trezor-firmware/pull/6483
[#6501]: https://github.com/trezor/trezor-firmware/pull/6501
[#6506]: https://github.com/trezor/trezor-firmware/pull/6506
[#6520]: https://github.com/trezor/trezor-firmware/pull/6520
[#6524]: https://github.com/trezor/trezor-firmware/pull/6524
[#6551]: https://github.com/trezor/trezor-firmware/pull/6551
[#6567]: https://github.com/trezor/trezor-firmware/pull/6567
[#6589]: https://github.com/trezor/trezor-firmware/pull/6589
[#6597]: https://github.com/trezor/trezor-firmware/pull/6597
[#6601]: https://github.com/trezor/trezor-firmware/pull/6601
[#6620]: https://github.com/trezor/trezor-firmware/pull/6620
[#6707]: https://github.com/trezor/trezor-firmware/pull/6707
[#6709]: https://github.com/trezor/trezor-firmware/pull/6709
[#6710]: https://github.com/trezor/trezor-firmware/pull/6710
[#6730]: https://github.com/trezor/trezor-firmware/pull/6730
[#6733]: https://github.com/trezor/trezor-firmware/pull/6733
[#6759]: https://github.com/trezor/trezor-firmware/pull/6759
[#6780]: https://github.com/trezor/trezor-firmware/pull/6780
[#6807]: https://github.com/trezor/trezor-firmware/pull/6807
[#6843]: https://github.com/trezor/trezor-firmware/pull/6843
[#6900]: https://github.com/trezor/trezor-firmware/pull/6900
[#6969]: https://github.com/trezor/trezor-firmware/pull/6969
[#6984]: https://github.com/trezor/trezor-firmware/pull/6984
[#7053]: https://github.com/trezor/trezor-firmware/pull/7053
[#7065]: https://github.com/trezor/trezor-firmware/pull/7065
[#7083]: https://github.com/trezor/trezor-firmware/pull/7083
[#7100]: https://github.com/trezor/trezor-firmware/pull/7100
[#7101]: https://github.com/trezor/trezor-firmware/pull/7101
[#7140]: https://github.com/trezor/trezor-firmware/pull/7140
[#7202]: https://github.com/trezor/trezor-firmware/pull/7202
[#7216]: https://github.com/trezor/trezor-firmware/pull/7216
[#7252]: https://github.com/trezor/trezor-firmware/pull/7252
[#7310]: https://github.com/trezor/trezor-firmware/pull/7310
[#7311]: https://github.com/trezor/trezor-firmware/pull/7311
[#7312]: https://github.com/trezor/trezor-firmware/pull/7312
[#7313]: https://github.com/trezor/trezor-firmware/pull/7313
[#7315]: https://github.com/trezor/trezor-firmware/pull/7315
[#7388]: https://github.com/trezor/trezor-firmware/pull/7388
[#7487]: https://github.com/trezor/trezor-firmware/pull/7487
[#7544]: https://github.com/trezor/trezor-firmware/pull/7544
[#7582]: https://github.com/trezor/trezor-firmware/pull/7582
[#7652]: https://github.com/trezor/trezor-firmware/pull/7652
[#7678]: https://github.com/trezor/trezor-firmware/pull/7678
[#7691]: https://github.com/trezor/trezor-firmware/pull/7691
[#7717]: https://github.com/trezor/trezor-firmware/pull/7717
[#7754]: https://github.com/trezor/trezor-firmware/pull/7754
[#7823]: https://github.com/trezor/trezor-firmware/pull/7823
[#7850]: https://github.com/trezor/trezor-firmware/pull/7850
[#7869]: https://github.com/trezor/trezor-firmware/pull/7869
[#7918]: https://github.com/trezor/trezor-firmware/pull/7918
[#7929]: https://github.com/trezor/trezor-firmware/pull/7929
[#7968]: https://github.com/trezor/trezor-firmware/pull/7968
[#7969]: https://github.com/trezor/trezor-firmware/pull/7969
[#7984]: https://github.com/trezor/trezor-firmware/pull/7984
[#8055]: https://github.com/trezor/trezor-firmware/pull/8055
[#8089]: https://github.com/trezor/trezor-firmware/pull/8089
[#8166]: https://github.com/trezor/trezor-firmware/pull/8166
[#8205]: https://github.com/trezor/trezor-firmware/pull/8205
[#8292]: https://github.com/trezor/trezor-firmware/pull/8292
[#8293]: https://github.com/trezor/trezor-firmware/pull/8293
[#8295]: https://github.com/trezor/trezor-firmware/pull/8295
[#8304]: https://github.com/trezor/trezor-firmware/pull/8304
[#8311]: https://github.com/trezor/trezor-firmware/pull/8311
[#8364]: https://github.com/trezor/trezor-firmware/pull/8364
