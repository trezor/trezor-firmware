# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

## [2.13.2] (16th December 2026)

### Added
- Ethereum: Clear signing THORChain (incl. Swapkit swaps in Trezor Suite), ENS, CoW Swap, and many other dApps.

### Changed
- Lowered the maximum auto-lock delay to 149 hours.  [#8304]
- [T2T1,T3T1,T3W1] Show an eye icon in the passphrase input as a hint that holding it reveals the passphrase.  [#8311]

### Removed
- Remove NEM and EOS support.  [#7969]
- Ethereum: MetaMask delegation contract removed from the EIP-7702 allowlist (experimental feature).  [#8205]
- Remove Tezos support.  [#8292]
- Remove Groestlcoin support.  [#8293]
- Remove SmartCash support.  [#8295]

### Fixed
- [T2T1,T2B1,T3B1,T3T1] Show the error screen instead of freezing when the firmware crashes inside an interrupt handler.  [#noissue]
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
- [T3W1] Hardened device attestation signing.

## [2.13.1] (18th November 2026)

### Added
- [T3T1,T3W1] Solana: Allow skipping the review of transactions with unknown instructions to avoid host timeouts.  [#7918]
- Solana: Add support for v1 transactions.  [#8055]
- Ethereum: Show names of well known addresses.  [#8089]
- [T2B1,T3B1] Show account, derivation path and message size in the context menu when signing or verifying a message.

### Changed
- [T2B1,T3B1] New navigation: the left button opens the context menu (or cancels when there is none), holding it activates Shift to scroll back with the right button. Summaries are confirmed by holding the right button.  [#7694]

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
- [T3W1] Enable Tropic firmware update.  [#7929]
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
- [T3T1,T3W1] Ethereum: Support calldata digest confirmation using ERC-8213.  [#7315]
- Solana: add support for off-chain message signing (OCMS) v1.  [#7053]
- Stablecoin yielding: Add Trezor Steakhouse WETH Prime vault.  [#7083]
- Stellar: Enable signing Soroban smart contract transactions (containing StellarInvokeHostFunctionOp).  [#3471]
- Stellar: Support signing Soroban authorization entries.  [#7312]

### Changed
- [T3W1] Switch to optimized THP implementation.  [#6442]

### Removed
- Solana: remove support for off-chain message signing (OCMS) v0.  [#7053]

### Fixed
- Tron: add `chunkify` support to SignTx address confirmation.  [#6730]
- [T3W1] Fix host disconnection handling.  [#7388]

## [2.12.3] (24th July 2026)

### Fixed
- [T3B1,T3T1] Fixed a crash during PIN verification when upgrading from firmware versions older than 2.9.0.  [#7354]

## [2.12.2] (22nd July 2026)

### Added
- Ethereum: Improved clear signing support.  [#6733]
- Tron: Claim voting rewards.  [#7101]

### Fixed
- Solana: Allow chunkified addresses.  [#3446]
- [T3W1] Fix menu closing after change of settings.  [#6211]
- Avoid failing backup flow on I/O errors.  [#6348]
- [T2B1,T2T1,T3B1,T3T1] Return an explicit error when try to derive seed on Bitcoin-only firmware.  [#6941]
- [T3W1] Close FIDO2 error popup after 4 seconds.  [#6984]
- Solana: Show program id instead of 'unsupported program' label.  [#7065]
- [T3W1] Fix device menu refresh.  [#7202]

### Security
- [T3W1] Discard low-order keys in THP Code Entry pairing.
- Ask user for confirmation of some previously hidden Solana instruction parameters.
- Solana: Fixed token transfer recipient for ALT addresses.
- Fix external input misidentification in bitcoin signing.
- Reject new external outputs in bitcoin replacement transactions.

## [2.12.1] (17th June 2026)

### Added
- Added support for `AccountDelete` transaction in Ripple.  [#6370]
- Support for Solana off-chain message signing (OCMS) v0.  [#6759]
- [T3W1] Added MCU device attestation with ML-DSA-44.  [#6807]
- [T3W1] Added Tap to Wake setting in device menu.  [#6900]

### Changed
- Solana System Program's Transfer instruction now allows multisig.  [#6843]

### Fixed
- [T2T1,T3T1] Hide written characters in passphrase keyboard.  [#6342]
- Improved Tron TRX transfer flow.  [#6520]
- Improve Stellar confirmations flows.  [#6709]

### Security
- [T2T1,T3T1] Fix device locking if only SD card protection is enabled.

## [2.12.0] (21st May 2026)

### Added
- Added UI flows for some ERC-4626 vault interactions.  [#6435]
- [T3W1] Prolonged minimal auto-suspend time during backup and recovery to 2 minutes.  [#6567]
- [T3T1,T3W1] Introduced font kerning.  [#6620]

### Changed
- Improved EVM address chunking.  [#6601]
- [T3W1] Made cancel option consistent across screens.  [#6707]

### Fixed
- Updated translations in Cardano flow.  [#5723]
- Re-introduced initial blob confirmation layout for Ethereum.  [#6597]
- [T3W1] Truncated device name on BLE pairing.  [#6710]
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
- [T3W1] Improved information on the Homescreen.  [#6501]
- Added support for `VoteWitnessContract` in Tron.  [#6524]

### Fixed
- [T3W1] Avoid THP deadlock over USB.  [#6506]
- [T3W1] Improved scrolling experience in longer menus.  [#6551]
- [T3W1] Fix device menu refresh on BLE-related events.  [#6589]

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
- [T3W1] Reset Tropic and retry command when alarm mode is detected.  [#6104]
- [T3W1] Introduce wear leveling of mac-and-destroy slots in Tropic.  [#6136]
- Added version build number to Features message.  [#6225]

### Changed
- [T3W1] Update Regulatory screen in the device menu.  [#6281]

### Fixed
- Allow loading translations with different BUILD_VERSION.  [#6228]
- [T2T1] Fixed FIDO credentials scrolling.  [#6236]
- [T3W1] Change bootscreen homebar text to 'Unlock'.  [#6257]
- [T2T1,T2B1,T3B1,T3W1] Fixed address chunkification in certain cases.  [#6279]

### Security
- Fixed side-channel vulnerability in BIP-39 mnemonic processing.

## [2.9.6] (10th December 2025)

### Fixed
- Fixed Stellar Amount and Bitcoin lock time font.  [#6109]
- [T3W1] Make sure to increment THP `seq_bit`.  [#6138]
- [T3W1] Don't stall THP handling during PIN unlock.  [#6145]
- [T3W1] Fixed external tamper trigger clearing.  [#6186]

## [2.9.5] (28th November 2025)

### Fixed
- Fixed tamper RSOD not showing.  [#6165]

## [2.9.4] (19th November 2025)

### Added
- Show an explicit warning when `ButtonRequest` ACK is delayed.  [#5884]
- Show warning on Ripple destination tag missing.  [#5931]
- [T3W1] Use LED effect for BLE pairing.  [#6076]

### Changed
- Deprecate ETH Holesky testnet and use Hoodi testnet instead.  [#5942]

### Fixed
- [T3W1] Erase BLE bonds too after entering wipe code.  [#5939]
- [T3W1] Restart BLE advertising after re-enabling BLE.  [#5952]
- Fix false "NO USB CONNECTION" warning on the home screen.  [#5980]
- [T3W1] Fix homescreen LED blinking.  [#5990]
- [T3W1] Improve speed of translations upload over bluetooth.  [#5995]
- [T3W1] Adjust random part of BLE device name during pairing.  [#6019]
- [T3W1] Synchronize LED and background in tutorial.  [#6022]
- Restart bluetooth on reboot from device menu.  [#6023]
- Removed warning screen for some non-ERC20 contract calls.  [#6032]
- Removed "More info" menu item from screens that don't have more info.  [#6053]
- [T2T1,T3T1,T3W1] Fixed touch issue causing stuck hold-to-confirm buttons.  [#6075]
- [T3W1] Reduce +/- buttons' size to allow more text to fit.  [#6096]
- [T3W1] Add missing `get_serial_number` handler.  [#6100]

## [2.9.3] (21st October 2025)

### Added
- [T3W1] Support using both Tropic and Optiga to protect PIN.  [#5845]
- [T3W1] Added support for Bluetooth toggling in the Device menu.  [#5911]
- [T3W1] Support device unlocking during THP handshake.  [#5922]
- [T3W1] Allow exporting device serial number.  [#5928]

### Changed
- [T3W1] Moved app name from the connection button to the Host Info screen.  [#5870]

### Fixed
- [T3W1] Cache THP host info also during credential-based pairing.  [#5867]
- Fix incorrect chunkified address rendering.  [#5882]
- [T3W1] Exit pairing screen when already paired host connects.  [#5897]

## [2.9.2] (internal release)

### Added
- Add dependency check between the PIN and the wipe code.  [#4446]
- Generation of SLIP-21 node for a new way of storing labels (using Evolu).  [#5220]
- [T3W1] Use Tropic in AuthenticateDevice.  [#5760]

### Fixed
- Don't allocate tracebacks in optimized builds.  [#5526]
- Allow backup check only when the backup exists.  [#5763]

## [2.9.1] (17th September 2025)

### Added
- Cardano: Add support for signing arbitrary messages.  [#3509]
- [T2B1,T3B1,T3T1] Added SLIP-24 swaps.  [#4951]
- [T3T1] Provider contract address in ETH approve.  [#5139]
- Add support for displaying the message hash when signing Ethereum EIP-712 typed data.  [#5344]

### Changed
- Change Unicode normalization from NFKC to NFC.  [#5106]
- Allow using Ethereum mainnet addresses on all non-Ethereum networks. This enables access to networks like Hyperliquid that use conflicting chain IDs and cannot obtain official SLIP-44 registration.  [#5134]
- Improved Stellar transaction signing interface for a more streamlined user experience.  [#5148]
- [T2B1,T3B1] Implement multi-item menus for Solana staking.  [#5189]
- Limit swipe detection to the component's bounds.  [#5314]
- Make space between value and unit non-breakable.  [#5464]

### Fixed
- Add optional value parameter in brightness setting flow.  [#4410]
- Fix Solana signing crash.  [#5308]
- Show homescreen after updating translations.  [#5316]
- [T3T1,T2T1] Do not hide the shown PIN until the touch is released.  [#5317]
- Fixed Solana signature failure.  [#5369]
- [T3B1,T3T1] Fix crash on first boot.  [#5378]
- [T3T1] Fix incomplete disabling of haptics.  [#5532]

## [2.9.0] (16th July 2025)

### Added
- Homescreen picture can now be uploaded using a stream instead of single protobuf message.  [#1120]
- Ethereum "approve" flow.  [#4542]
- Added new translation blob format to support larger fonts.  [#4975]

### Changed
- Migrate storage to version 6.  [#4747]
- [T2B1,T3B1] Changed unknown contract address warning screen.  [#5045]
- [T3T1] Change multiple accounts warning to danger.  [#5218]

### Removed
- Remove BNB Beacon Chain support.  [#4227]
- Remove Turkish language support.  [#5108]
- [T2T1] Don't enter/exit menu via horizontal swipe.  [#5189]
- [T3T1] Don't enter/exit menu via horizontal swipe.  [#5189]

### Fixed
- [T3T1] Show confirmation layout after sending address, public key or signature to host.  [#3666]
- Fixed tutorial-related translations.  [#3821]
- [T2B1,T3B1] Fix horizontal scroll of the title when setting Wipe code.  [#4750]
- [T3T1] Not being able to tap to continue in request number dialog.  [#4751]
- Don't confirm known Solana tokens' details.  [#5043]
- [T2B1,T3B1] Fix screen title when confirming installation.  [#5057]
- [T3T1] Incorrect number of shares input.  [#5099]
- Delay "enter passphrase on host" dialog.  [#5114]

## [2.8.10] (21st May 2025)

### Added
- [T3B1] Upgrade bundled bootloader to 2.1.10.
- Add Nostr support (in debug mode only!).  [#4160]
- [T3T1] Visual cues to distinguish unlocked state on Homescreen.  [#4964]
- Solana: rent fee calculation  [#4933]
- Solana: loadable token definitions  [#3541]

### Fixed
- Replaced "next page" icon with "..." ellipsis when confirming long message.  [#4623]
- [T2T1] Fixed upgrade confirmation text overflow.  [#4771]
- [T2T1] Fixed Solana staking dialog fonts.  [#4786]
- [T2B1,T3B1] Fixed Solana staking dialog title.  [#4787]
- Updated EIP-1559 fee-related labels.  [#4819]
- Allow firmware upgrade even if language change failed.  [#4827]
- Solana: fees calculation is now exact  [#4965]

## [2.8.9] (19th March 2025)

### Added
- Ability to cancel recovery on word count selection screen.  [#3503]
- [T2T1] Account info for ETH transactions.  [#3536]
- New UI for confirming long messages.  [#4541]
- Solana staking confirmation dialogs.  [#4560]
- [T3T1] Upgrade bundled bootloader to 2.1.10.  [#4665]

### Changed
- [T3T1] Changed "swipe to continue" to "tap to continue". Screens still respond to swipe-up, but the preferred interaction method is now tapping the lower part of the screen.  [#4571]

### Fixed
- Cancelling device recovery after aborting from Suite.  [#3503]

## [2.8.8] (19th February 2025)

### Fixed
- [T2B1,T3B1] Fix "PIN attempts exceeded" screen.  [#3324]
- [T3B1] Fix behavior of a button press during "hold to confirm".  [#3772]
- [T2T1] Fix wrong RSOD color on some older Model T devices.  [#4491]
- [T3T1] Fixed flashing old content when fading.  [#4492]
- [T3B1] Fix backup failing if middle button is pressed during confirmation.  [#4500]
- [T2T1] Fixed a bug resulting in restarting the recovery flow when inputting 33-word mnemonic.  [#4537]

## [2.8.7] (22nd January 2025)

### Added
- Add benchmark application.  [#4101]
- Show last typed PIN number for short period of time.  [#3863]
- Add P2WSH support for Unchained BIP32 paths.  [#4271]
- Entropy check workflow in ResetDevice.  [#4155]
- Added support for lexicographic sorting of pubkeys in multisig.  [#4351]
- [T3W1] STWLC38 nvm patch and config update from host.  [#4462]

### Changed
- Simplify UI of Cardano transactions initiated by Trezor Suite.  [#4284]
- [T2T1,T2B1] Included bootloader 2.1.8.
- [T3T1] Included bootloader 2.1.9.
- Improve UI synchronization, ordering, and responsiveness (Global Layout project).  [#2299]
- Improve device responsiveness by removing unnecessary screen refreshes.  [#3633]
- Forbid multisig to singlesig change outputs.  [#4351]
- Forbid per-node paths in multisig change outputs and multisig receive addresses.  [#4351]

### Removed
- Removed deprecated Unchained Capital's multisig path.  [#4351]

### Fixed
- [T3T1] Show account info in ETH send/stake flow.  [#3536]
- Fix ETH account number detection.  [#3627]
- [T3T1] Fix XPUB confirmed success screen title.  [#3947]
- [T3T1] Display menu items on two lines when one line is not enough.  [#4019]
- [T2T1] Fix spending decred stake outputs.  [#4161]
- [T3T1] Fix missing footer page hints in info about remaining shares in super-shamir recovery.  [#4165]
- [T3T1] Fix swipe in ETH stake flow menu and address confirmation.  [#4167]
- New EVM call contract flow UI.  [#4251]
- [T3T1] Add instruction to Swipe up after changing brightness.  [#4261]
- Fix translation of the 'Enable labeling' screen.  [#3813]
- [T3T1] Add swipe back in FIDO confirm flow menu.  [#4176]
- [T3T1] Make swipe back action in tutorial flow menu consistent with menu cancel action.  [#4294]
- [T3T1] Fix color and icon for 'Success' string in `set_brightness` flow.  [#4295]
- [T2B1,T3B1,T3T1] Improve paginated blob display.  [#4302]
- [T3T1] Fix incorrect navigation in handy menu while signing BTC message.  [#4309]
- [T3T1] Fix information screen when signing BTC fee bump transaction.  [#4326]
- [T2B1,T3B1] UI: Fix auto-mover hitting wall scenario.  [#3692]
- [T3T1] Fix unexpected info button when confirming passphrase coming from host.  [#4402]
- [T3T1] Fix swiping into empty page.  [#4421]

## [2.8.6] (internal release)

## [2.8.5] (internal release)

## [2.8.4] (internal release)

## [2.8.3] (18th September 2024)

### Added
- [T3T1] Added reassuring screen when entering empty passphrase.  [#4054]
- Reduce the choices to select wordcount when unlocking repeated backup to 20 or 33.  [#4099]

### Changed
- Changed prefix of public key returned by `get_ecdh_session_key` for curve25519.  [#4093]
- Renamed MATIC to POL, following a network upgrade.  [#4151]
- [T3B1,T3T1] Included bootloader 2.1.8.

### Removed
- Removed `display_random` feature.  [#4119]

### Fixed
- [T3T1] Improved ETH staking flow.
- [T3T1] Redesigned FIDO2 UI.  [#3797]
- [T3T1] Improved ETH send flow.  [#3858]
- Fix persistent word when going to previous word during recovery process.  [#3859]
- [T2B1] Fix display orientation _south_.  [#3990]
- Fixed SLIP-10 fingerprints for ed25519 and curve25519.  [#4093]
- [T3T1] Added missing info about remaining shares in super-shamir recovery.  [#4142]

## [2.8.1] (21st August 2024)

### Added
- [T3B1] Added support for T3B1.  [#3728]
- [T3T1] Added PIN keyboard animation.  [#3885]
- [T3T1] Added menu entry animation.  [#3896]
- Improve precision of PIN timeout countdown.  [#4000]
- [T3T1] New UI of confirming interaction-less firmware update.  [#4030]

### Changed
- [T3T1] Smoothened screen transitions by removing backlight fading.
- [T3T1] Improved resuming of interrupted animations.  [#3987]
- [T3T1] Improve instruction screens during multi-share recovery process.  [#3992]
- [T3T1] Improve share words swiping animation.  [#4063]

### Fixed
- [T2T1,T3T1] Added a progress indicator for the formatting operation.  [#3035]
- [T3T1] Improved screen brightness settings.  [#3969]
- [T3T1] Improve touch layer precision.  [#3972]
- [T3T1] Fix More info screen during multi-share backup creation.  [#4006]
- [T3T1] Fixed title sometimes not fitting into result screen.  [#4023]
- [T3T1] Adjusted detection of swipes: vertical swipes are preferred over horizontal swipes.  [#4060]
- Solana: added support for deprecated AToken Create `rent_sysvar` argument.  [#3976]

## [2.8.0] (9th July 2024)

### Added
- [T3T1] Animated device label on homescreen/lockscreen.  [#3895]
- [T3T1] Improved change homescreen flow.  [#3907]
- [T3T1] Added word counter during wallet creation.  [#3917]
- [T2B1,T3T1] Expose value of the Optiga SEC counter in `Features` message.

### Changed
- Reworked PIN processing.

### Removed
- CoSi functionality.  [#3442]

### Fixed
- [T3T1] Fixed swipe back from address QR code screen.  [#3919]
- [T3T1] Fixed device authenticity check.  [#3922]
- [T3T1] Improve swipe behavior and animations.  [#3965]
- [T2B1,T3T1] Increase Optiga read timeout to avoid spurious RSODs.


## [2.7.2] (14th June 2024)

### Fixed
- [T3T1] Fixed device authenticity check.  [#3922]
- [T3T1] Wrong XPUB screen title.  [#3911]
- [T2B1] Fixed device freeze after setup.  [#3925]
- Translation fixes.  [#3916]


## [2.7.1] (internal release)

### Added
- [T2T1] Added user adjustable brightness setting.  [#3208]
- Added basic support for STM32U5.  [#3370]
- Cardano: Added support for tagged sets in CBOR (tag 258).  [#3496]
- Cardano: Added support for Conway certificates.  [#3496]
- Added ability to request Shamir backups with any number of groups/shares.  [#3636]
- Added support for repeated backups.  [#3640]
- [T2T1] Allow SD card hotswap based on production date.  [#3940]
- Support extendable backup flag in SLIP-39.
- [T3T1] User interface implementation.

### Changed
- Cardano: Increased max URL length to 128 bytes.  [#3496]
- [T3T1] Upgrade to bootloader 2.1.6.  [#3855]

### Fixed
- Translate also texts for PIN progress loaders.  [#3520]


## [2.7.0] (20th March 2024)

### Added
- Add translations capability.  [#3206]
- Stellar: add support for `StellarClaimClaimableBalanceOp`.  [#3434]
- [T2B1] Add loader to homescreen when locking the device.  [#3440]
- Allow for going back to previous word in recovery process.  [#3458]
- Clear sign ETH staking transactions on Everstake pool.  [#3517]
- Send BIP-380 descriptor in GetPublicKey response.  [#3539]

### Changed
- Display descriptors for BTC Taproot public keys.  [#3475]

### Fixed
- [T2T1] Fixed blank display delay on startup when display orientation is set to other than north.  [#3244]
- Improved UI of multiple Solana instructions.  [#3445]
- Solana multisig instruction warning will be displayed before instruction details are displayed.  [#3445]
- Fixed Solana Memo instruction being unknown - it will now be recognized and displayed properly.  [#3445]
- [T2B1] Add missing semicolon character to the passphrase entry.  [#3477]


## [2.6.4] (20th December 2023)

### Added
- Added Solana support.  [#3359]

### Changed
- Always display Ethereum fees in Gwei.  [#3246]

### Fixed
- Fix invalid encoding of signatures from Optiga.  [#3411]
- [T2B1] Re-added missing address confirmation screens.  [#3424]


## [2.6.3] (15th November 2023)

### Added
- Support interaction-less upgrade.  [#2919]
- Allowed non-zero address index in Cardano staking paths.  [#3242]
- [T2B1] Turn the screen off when device is locked, to prolong OLED life.  [#3377]

### Changed
- [T2T1] Adjust buttons used for scrolling multipage content.  [#2888]

### Fixed
- [T2T1] Fixed backlight flickering at the end of PIN loader animation.  [#3311]


## [2.6.2] (internal release)

### Added
- [T2B1] Integrate Optiga into PIN verification.  [#3296]


## [2.6.1] (internal release)

### Added
- [T2B1] Implement UI.  [#2610]
- QR code display when exporting XPUBs.  [#3047]
- Added hw model field to all vendor headers.  [#3048]
- Added firmware update without interaction.  [#3205]
- Split builds of different parts to use simple util.s assembler, while FW+bootloader use interconnected ones.  [#3205]
- Add support for address chunkification in Receive and Sign flow.  [#3237]
- [T2B1] Implement device authentication.  [#3255]
- [T2B1] Use Optiga as a source of randomness in seed generation.  [#3256]

### Changed
- [T2T1] Changed design of the path warning screen.  [#2161]
- Update to MicroPython 1.19.1.  [#2341]
- Introduce multisig warning to BTC receive flow.  [#2937]
- Introduce multiple account warning to BTC send flow.  [#2937]

### Removed
- MUE coin support.  [#3216]

### Fixed
- [T2T1] Fixed gamma correction settings for.  [#2955]
- [T2T1] Fix more info button on shamir recovery screen.  [#3218]


## [2.6.0] (19th April 2023)

### Added
- Signed Ethereum network and token definitions from host.  [#15]
- CoSi collective signatures on Model T.  [#450]
- Support Ledger Live legacy derivation path `m/44'/coin_type'/0'/account`.  [#1749]
- Updated bootloader to 2.1.0.  [#1901]
- Show source account path in BTC signing.  [#2151]
- Show path for internal outputs in BTC signing.  [#2152]
- Add model info to image and check when installing bootloader, prevent bootloader downgrade.  [#2623]
- Allow proposed Casa m/45' multisig paths for Bitcoin and Ethereum.  [#2682]
- Support for external reward addresses in Cardano CIP-36 registrations.  [#2692]
- Add address confirmation screen to EIP712 signing flow.  [#2818]
- Add the possibility of rebooting the device into bootloader mode.  [#2841]

### Changed
- Switched to redesigned, Rust-based user interface.  [#1922]
- Ignore channel ID in U2F.  [#2205]
- Micropython code optimizations to make the code take less flash space.  [#2525]
- CPU Frequency increased to 180 MHz.  [#2587]
- Fixed display blinking by increasing backlight PWM frequency.  [#2595]
- Updated FAT FS library to R0.15.  [#2611]
- Auto-lock timer is no longer restarted by USB messages, only touch screen activity.  [#2651]
- Updated UI and terminology in Cardano CIP-36 registrations.  [#2692]
- Ethereum's EIP-712 signing no longer restricts the maximum field size to 1024 bytes.  [#2746]
- Force basic attestation in FIDO2 for google.com.  [#2834]

### Fixed
- Enable Trezor to work as a FIDO2 authenticator for Apple.  [#2784]
- Fix RNG for bootloader and make insecure PRNG opt-in, not opt-out.  [#2899]

### Security
- Match and validate script type of change-outputs in Bitcoin signing.


## [2.5.3] (16th November 2022)

### Added
- Optimize touch controller communication.  [#262]
- Add SLIP-0025 CoinJoin accounts.  [#2289]
- Show red error header when USB data pins are not connected.  [#2366]
- Add support for Zcash unified addresses.  [#2398]
- Using hardware acceleration (dma2d) for rendering.  [#2414]
- Add stack overflow detection.  [#2427]
- Show fee rate when replacing transaction.  [#2442]
- Support SetBusy message.  [#2445]
- Add serialize option to SignTx.  [#2507]
- Support for Cardano CIP-36 governance registration format.  [#2561]
- Implement CoinJoin requests.  [#2577]

### Changed
- Extend decimals of fee rate to 2 digits.  [#2486]
- Display only sat instead of sat BTC.  [#2487]
- Remove old BulletProof code from Monero.  [#2570]

### Fixed
- Fix sending XMR transaction to an integrated address.  [#2213]
- Fix XMR primary address display.  [#2453]


## [2.5.2] (17th August 2022)

### Added
- Add model R emulator  [#2230]
- Add support for Monero HF15 features.  [#2232]
- Add basic Trezor Model R hardware support  [#2243]
- Show the fee rate on the signing confirmation screen.  [#2249]
- Jump and stay in bootloader from firmware through SVC call reverse trampoline.  [#2284]
- Expose raw pixel access to Rust  [#2297]
- Add RGB LED for Model R  [#2300]
- Boardloader capabilities structure  [#2324]
- Support for Cardano Babbage era transaction items  [#2354]
- Add "Show All"/"Show Simple" choice to Cardano transaction signing  [#2355]
- Documentation for embedded C+Rust debugging  [#2380]
- Show thousands separator when displaying large amounts.  [#2394]

### Changed
- Refactor and cleanup of Monero code.  [#642]
- Remove power-down power-up cycle from touch controller initialization in firmware  [#2130]
- Updated secp256k1-zkp.  [#2261]
- Cardano internal refactors  [#2313]
- Allow Cardano's `required_signers` in ordinary and multisig transactions
  Allow Cardano's `datum_hash` in non-script outputs  [#2354]

### Removed
- Removed support for obsolete Monero hardfork 12 and below  [#642]
- Remove firmware dumping capability.  [#2433]

### Fixed
- _(Emulator)_ Emulator window will always react to shutdown events, even while waiting for USB packets.  [#973]
- Ensure correct order when verifying external inputs in Bitcoin signing.  [#2415]
- Fix Decred transaction weight calculation.  [#2422]


## 2.5.1 [18th May 2022]

### Added
- Support Bitcoin payment requests.  [#1430]
- Show "signature is valid" dialog when VerifyMessage succeeds.  [#1880]
- Support ownership proofs for Taproot addresses.  [#1944]
- Add extra check for Taproot scripts validity.  [#2077]
- Support Electrum signatures in VerifyMessage.  [#2100]
- Support Cardano Alonzo-era transactions (Plutus).  [#2114]
- Support unverified external inputs.  [#2144]
- Support Zcash version 5 transaction format  [#2166]
- Add firmware hashing functionality.  [#2239]

### Changed
- Ensure input's script type and path match the scriptPubKey.  [#1018]
- Automatically choose best size and encoding for QR codes.  [#1751]
- Bitcoin bech32 addresses are encoded in lower-case for QR codes.  [#1751]
- Full type-checking for Python code (except Monero app).  [#1939]
- \[debuglink] Do not wait for screen refresh when _disabling_ layout watching.  [#2135]

### Removed
- GAME, NIX and POLIS support.  [#2181]

### Fixed
- EIP-1559 transaction correctly show final Hold to Confirm screen.  [#2020]
- Fix sighash computation in proofs of ownership.  [#2034]
- Fix domain-only EIP-712 hashes (i.e. when `primaryType`=`EIP712Domain`).  [#2036]
- Support EIP-712 messages where a struct type is only used as an array element.  [#2167]

### Security
- Fix a coin loss vulnerability related to replacement transactions with multisig inputs and unverified external inputs.

### Incompatible changes
- Trezor will refuse to sign UTXOs that do not match the provided derivation path (e.g., transactions belonging to a different wallet, or synthetic transaction inputs).  [#1018]


## 2.4.3 [8th December 2021]

### Added
- Convert timestamps to human-readable dates and times.  [#741]
- Support no_script_type option in SignMessage.  [#1586]
- Show address confirmation in SignMessage.  [#1586]
- Support pre-signed external Taproot inputs in Bitcoin.  [#1656]
- Show warning dialog in SignMessage if a non-standard path is used.  [#1656]
- Support spending from Taproot UTXOs.  [#1656]
- Support GetAddress for Taproot addresses.  [#1656]
- Support sending to Taproot addresses.  [#1656]
- Support replacement transactions with Taproot inputs in Bitcoin.  [#1656]
- Support of BIP-340 Schnorr signatures (using secp256k1-zkp).  [#1678]
- Support for Taproot descriptors.  [#1710]
- Ethereum: support 64-bit chain IDs.  [#1771]
- Support for Cardano multi-sig transactions, token minting, script addresses, multi-sig keys, minting keys and native script verification.  [#1772]
- For compatibility with other Cardano implementations, it is now possible to specify which Cardano derivation type is used.  [#1783]
- Full type-checking for Ethereum app.  [#1794]
- Ethereum - support for EIP712 - signing typed data.  [#1835]
- Stellar: add support for StellarManageBuyOfferOp and StellarPathPaymentStrictSendOp.  [#1838]
- Add script_pubkey field to TxInput message.  [#1857]

### Changed
- Cardano root is derived together with the normal master secret.  [#1231]
- Update QR-code-generator library version.  [#1639]
- Faster ECDSA signing and verification (using secp256k1-zkp).  [#1678]
- Most Stellar fields are now required on protobuf level.  [#1755]
- Type-checking enabled for apps.stellar.  [#1755]
- Updated micropython to version 1.17.  [#1789]
- Errors from protobuf decoding are now more expressive.  [#1811]

### Removed
- Disable previous transaction streaming in Bitcoin if all internal inputs are Taproot.  [#1656]
- Remove BELL, ZNY support.  [#1872]

### Fixed
- Remove altcoin message definitions from bitcoin-only build.  [#1633]
- Ethereum: make it optional to view the entire data field when signing transaction.  [#1819]

### Security
- Ensure that the user is always warned about non-standard paths.
- Avoid accidental build with broken stack protector.  [#1642]

### Incompatible changes
- Session must be configured with Initialize(derive_cardano=True), otherwise Cardano functions will fail.  [#1231]
- Timebounds must be set for a Stellar transaction.  [#1755]
- Cardano derivation type must be specified for all Cardano functions.  [#1783]
- Ethereum non-EIP-155 cross-chain signing is no longer supported.  [#1794]
- Stellar: rename StellarManageOfferOp to StellarManageSellOfferOp, StellarPathPaymentOp to StellarPathPaymentStrictReceiveOp and StellarCreatePassiveOfferOp to StellarCreatePassiveSellOfferOp.  [#1838]


## 2.4.2 [16th September 2021]

### Added
- [emulator] Added option to dump detailed Micropython memory layout  [#1557]
- Support for Ethereum EIP1559 transactions  [#1604]
- Re-enabled Firo support  [#1767]

### Changed
- Converted all remaining code to common layouts.  [#1545]
- Memory optimization of BTC signing and CBOR decoding.  [#1581]
- Cardano transaction parameters are now streamed into the device one by one instead of being sent as one large object  [#1683]
- Thanks to transaction streaming, Cardano now supports larger transactions (tested with 62kB transactions, but supposedly even larger transactions are supported)  [#1683]
- Refactor RLP codec for better clarity and some small memory savings.  [#1704]
- Refer to `m/48'/...` multisig derivation paths as BIP-48 instead of Purpose48.  [#1744]

### Removed
- Removed support for Lisk  [#1765]

### Fixed
- Disable TT features (SD card, SBU, FAT) for T1 build.  [#1163]
- It is no longer possible to sign Cardano transactions containing paths belonging to multiple accounts (except for Byron to Shelley migration)  [#1683]
- Add new rpId to Binance's FIDO definition.  [#1705]
- Don't use format strings in keyctl-proxy  [#1707]
- Properly respond to USB events while on a paginated screen.  [#1708]

### Incompatible changes
- Due to transaction streaming in Cardano, it isn't possible to return the whole serialized transaction anymore. Instead the transaction hash, transaction witnesses and auxiliary data supplement are returned and the serialized transaction needs to be assembled by the client.  [#1683]


## 2.4.1 [14th July 2021]

### Added
- ButtonRequest for multi-page views contains number of pages.  [#1671]

### Changed
- Converted altcoin apps to common layout code.  [#1538]
- Reimplement protobuf codec and library in Rust  [#1541]
- Cardano: Reintroduce maximum transaction output size limitation  [#1606]
- Cardano: Improve address validation and decouple it from address derivation  [#1606]
- Cardano: Remove sorting of policies, assets and withdrawals. Rather add them to the transaction in the order they arrived in.  [#1672]
- Cardano: Forbid withdrawals with the same path in a single transaction  [#1672]

### Removed
- Removed support for Firo  [#1647]
- Removed support for Hatch  [#1650]

### Fixed
- Unify Features.revision reporting with legacy  [#1620]
- Fix red screen on shutdown.  [#1658]
- Empty passphrase is properly cached in Cardano functions  [#1659]

### Security
- Ensure that all testnet coins use SLIP-44 coin type 1.
- Disable all testnet coins from accessing Bitcoin paths.
- Restrict BIP-45 paths to Bitcoin and coins with strong replay protection.
- Fix operation source account encoding in Stellar.


## 2.4.0 [9th June 2021]

### Added
- Decred staking.  [#1249]
- Locking the device by holding finger on the homescreen for 2.5 seconds.  [#1404]
- Public key to ECDHSessionKey.  [#1518]
- Rust FFI for MicroPython.  [#1540]

### Changed
- Support PIN of unlimited length.  [#1167]
- Allow decreasing the output value in RBF transactions.  [#1491]
- Cardano: Allow stake pool registrations with zero margin.  [#1502]
- Cardano: Assets are now shown as CIP-0014.  [#1510]
- Random delays use ChaCha-based DRBG instead of HMAC-DRBG.  [#1554]
- Reduce memory fragmentation by clearing memory after every workflow.  [#1565]
- Update some FIDO icons.  [#1456]

### Fixed
- Import errors on T1 startup.  [#24]
- Improve wording when showing multisig XPUBs.  [#1431]


## 2.3.6 [15th February 2021]

### Added
- Compatibility paths for Unchained Capital.  [#1467]

## 2.3.5 [10th February 2021]

### Added
- CoinJoin preauthorization and signing flow.  [#1053]
- Value of the `safety-checks` setting to the `Features` message.  [#1193]
- ERC20 tokens show contract address for confirmation. Unknown ERC20 tokens show wei amount.  [#800]
- Replacement transaction signing for replace-by-fee and PayJoin.  [#1292]
- Support for Output Descriptors export.  [#1363]
- Paginated display for signing/verifying long messages.  [#1271]
- Show Ypub/Zpub correctly for multisig GetAddress.  [#1415]
- Show amounts in mBTC, uBTC and sat denominations.  [#1369]

### Changed
- The `safety-checks` setting gained new possible value `PromptTemporarily` which overrides safety checks until device reboot.  [#1133]
- Protobuf codec now enforces `required` fields and pre-fills default values.  [#379]
- `TxAck` messages are now decoded into "polymorphic" subtypes instead of the common `TxAck` type.
- Bump nanopb dependency to 0.4.3.  [#1105]
- BIP-32 paths must now match a pre-defined path schema to be considered valid.  [#1184]
- Minimum auto-lock delay to 1 minute. The former value of 10 seconds still applies for debug builds.  [#1351]
- It is again possible to sign for Ethereum clones that are not officially supported.  [#1335]
- Bump nanopb dependency to 0.4.4.  [#1402]
- Automatic breaking text on whitespace.  [#1384]
- Introduced limit of 32 characters for device label.  [#1399]

### Deprecated

### Removed
- PIVX support
- dropped debug-only `DebugLinkShowText` functionality

### Fixed
- Path warning is not shown on `GetAddress(show_display=False)` call.  [#1206]
- Settings are also erased from RAM when device is wiped.  [#1322]

### Security

## 2.3.4 [7th October 2020]

### Added
- Support for the upcoming Monero hard fork.  [#1246]

### Changed

### Deprecated

### Removed

### Fixed

### Security


## 2.3.3 [2nd September 2020]

### Added
- Running the frozen version of the emulator doesn't need arguments.  [#1115]
- XVG support.  [#1165]
- Hard limit on transaction fees. Can be disabled using `safety-checks`. [#1087]

### Changed
- Print inverted question mark for non-printable characters.
- Remove pre-fill bar from text rendering functions.  [#1173]
- Display coin name when signing or verifying messages.  [#1159]
- Allow spending coins from Bitcoin paths if the coin has implemented strong replay protection via `SIGHASH_FORKID`.  [#1188]

### Deprecated

### Removed
- Remove ETP, GIN, PTC, ZEL support.
- Drop support for signing Zcash v3 transactions.  [#982]

### Fixed
- CRW addresses are properly generated.  [#1139]
- Fix boot loop after uploading invalid homescreen.  [#1118]
- Allow 49/x not 49/x' for Casa.  [#1190]
- Make sure Homescreen is properly initialized.  [#1095]

### Security
- Show non-empty passphrase on device when it was entered on host.
- Show warning if nLockTime is set but ineffective due to all nSequence values being 0xffffffff.

## 2.3.2 [5th August 2020]

### Added
- Soft lock.  [#958]
- Auto lock.  [#1027]
- Dedicated `initialized` field in storage.
- Support EXTERNAL transaction inputs with a SLIP-0019 proof of ownership.  [#1052]
- Support pre-signed EXTERNAL transaction inputs.
- Support multiple change-outputs.  [#1098]
- New option `safety-checks` allows overriding "forbidden key path" errors.  [#1126]
- Support for Cardano Shelley.  [#948]

### Changed
- `Features.pin_cached` renamed to `unlocked`.
- Forbid all settings if the device is not yet initialized.  [#1056]
- Rewrite USB codec and Protobuf decoder to be more memory-efficient.  [#1089]
- Allow compatibility namespaces for Casa and Green Address.

### Deprecated
- Deprecate `overwintered` field in `SignTx` and `TxAck`.

### Removed
- Generated protobuf classes now do not contain deprecated fields.

### Fixed
- Fix cancel icon in PIN dialog.  [#1042]
- Fix repaint bug in QR code rendering.  [#1067]
- Fix QR code overlapping in Monero address.  monero-gui#2960, [#1074]
- Re-introduce ability to spend pre-Overwinter UTXO on Zcash-like coins.  [#1030]

## 2.3.1 [June 2020]

### Changed
- Refactor Bitcoin signing
- Refactor Keychain into a decorator

### Security
- Stream previous tx also for Segwit inputs

## 2.3.0 [April 2020]

### Added
- Cache up to 10 sessions (passphrases)
- SD card protection
- Show xpubs with multisig get_address
- Introduce FatFS (version 0.14)
- Support Ed25519 in FIDO2

### Changed
- Passphrase redesign
- Upgrade MicroPython to 1.12

### Fixed
- Properly limit passphrase to 50 bytes and not 50 characters
- Monero: add confirmation dialog for unlock_time

## 2.2.0 [January 2020]

### Added
- Add feature to retrieve the next U2F counter.
- Wipe code.
- Add screen for time bounds in Stellar.

### Fixed
- Fix continuous display blinking with Android in U2F.
- U2F UX improvements.

### Changed
- Rework Recovery persistence internally.

### Removed
- Remove unused ButtonRequest.data field.
- Disallow changing of settings via dry-run recovery.

## 2.1.8 [November 2019]

### Added
- Support Tezos 005-BABYLON hardfork.
- Show XPUBs in GetAddress for multisig.

### Security
- Security improvements.

## 2.1.7 [October 2019]

### Fixed
- Fix low memory issue.

## 2.1.6 [October 2019]

### Added
- Super Shamir.
- FIDO2.
- FIDO2 credential management via trezorctl.
- BackupType in Features.

### Changed
- Refactor Shamir related codebase.

### Fixed
- Fix storage keys module visibility bug (6ad329) introduced in 2.1.3 (46e4c0) which was breaking upgrades.

## 2.1.5 [September 2019]

### Added
- Binance Coin support.
- Introduce Features.Capabilities.

### Fixed
- Fix for sluggish U2F authentication when using Shamir.
- Fix UI for Shamir with 33 words.
- Fix Wanchain signing.

## 2.1.4 [August 2019 hotfix]

### Fixed
- Shamir Backup reset device hotfix.

## 2.1.3 [August 2019]

### Added
- Shamir Backup with Recovery persistence.

### Fixed
- Touchscreen freeze fix.
- Fix display of non-divisible OMNI amounts.

## 2.1.2 [unreleased]

### Added
- Shamir Backup feature preview.

## 2.1.1 [June 2019]

### Added
- EOS support.
- Set screen rotation via user setting.
- Display non-zero locktime values.

### Changed
- Don't rotate the screen via swipe gesture.
- More strict path validations.

### Fixed
- Hotfix for touchscreen freeze.
- Monero UI fixes.
- Speed and memory optimizations.

## 2.1.0 [March 2019]

### Added
- New coins: ATS, AXE, FLO, GIN, KMD, NIX, PIVX, REOSC, XPM, XSN, ZCL.
- New ETH tokens.

### Fixed
- Ripple, Stellar, Cardano and NEM fixes.

### Changed
- Included bootloader 2.0.3.

### Security
- Security improvements.
- Upgraded to new storage format.

## 2.0.10 [December 2018]

### Added
- Add support for OMNI layer: OMNI/MAID/USDT.
- Add support for new coins: BTX, CPC, GAME, RVN.
- Add support for new Ethereum tokens.

### Changed
- Included bootloader 2.0.2.

### Fixed
- Fix Monero payment ID computation.
- Fix issue with touch screen and flickering.

## 2.0.9 [November 2018]

### Fixed
- Small Monero and Segwit bugfixes.

## 2.0.8 [October 2018]

### Added
- Monero support.
- Cardano support.
- Stellar support.
- Ripple support.
- Tezos support.
- Decred support.
- Groestlcoin support.
- Zencash support.
- Zcash sapling hardfork support.
- Implemented seedless setup.

## 2.0.7 [June 2018]

### Added
- Bitcoin Cash cashaddr support.
- Zcash Overwinter hardfork support.
- NEM support.
- Lisk support.
- Show warning on home screen if PIN is not set.
- Support for new coins (BTCP, FUJI, VTC, VIA, XZC).
- Support for new Ethereum networks (EOSC, ETHS, ELLA, CTL, EGEM, WAN).
- Support for 500+ new Ethereum tokens.

## 2.0.6 [March 2018]

### Added
- Add special characters to passphrase keyboard.

### Fixed
- Fix layout for Ethereum transactions.
- Fix public key generation for SSH and GPG.

## 2.0.5 [March 2018]

### Added
- First public release.

[#15]: https://github.com/trezor/trezor-firmware/pull/15
[#24]: https://github.com/trezor/trezor-firmware/pull/24
[#69]: https://github.com/trezor/trezor-firmware/pull/69
[#97]: https://github.com/trezor/trezor-firmware/pull/97
[#262]: https://github.com/trezor/trezor-firmware/pull/262
[#379]: https://github.com/trezor/trezor-firmware/pull/379
[#450]: https://github.com/trezor/trezor-firmware/pull/450
[#642]: https://github.com/trezor/trezor-firmware/pull/642
[#741]: https://github.com/trezor/trezor-firmware/pull/741
[#800]: https://github.com/trezor/trezor-firmware/pull/800
[#948]: https://github.com/trezor/trezor-firmware/pull/948
[#958]: https://github.com/trezor/trezor-firmware/pull/958
[#973]: https://github.com/trezor/trezor-firmware/pull/973
[#982]: https://github.com/trezor/trezor-firmware/pull/982
[#1018]: https://github.com/trezor/trezor-firmware/pull/1018
[#1027]: https://github.com/trezor/trezor-firmware/pull/1027
[#1030]: https://github.com/trezor/trezor-firmware/pull/1030
[#1042]: https://github.com/trezor/trezor-firmware/pull/1042
[#1049]: https://github.com/trezor/trezor-firmware/pull/1049
[#1052]: https://github.com/trezor/trezor-firmware/pull/1052
[#1053]: https://github.com/trezor/trezor-firmware/pull/1053
[#1056]: https://github.com/trezor/trezor-firmware/pull/1056
[#1067]: https://github.com/trezor/trezor-firmware/pull/1067
[#1074]: https://github.com/trezor/trezor-firmware/pull/1074
[#1087]: https://github.com/trezor/trezor-firmware/pull/1087
[#1089]: https://github.com/trezor/trezor-firmware/pull/1089
[#1095]: https://github.com/trezor/trezor-firmware/pull/1095
[#1098]: https://github.com/trezor/trezor-firmware/pull/1098
[#1105]: https://github.com/trezor/trezor-firmware/pull/1105
[#1115]: https://github.com/trezor/trezor-firmware/pull/1115
[#1118]: https://github.com/trezor/trezor-firmware/pull/1118
[#1120]: https://github.com/trezor/trezor-firmware/pull/1120
[#1126]: https://github.com/trezor/trezor-firmware/pull/1126
[#1133]: https://github.com/trezor/trezor-firmware/pull/1133
[#1139]: https://github.com/trezor/trezor-firmware/pull/1139
[#1159]: https://github.com/trezor/trezor-firmware/pull/1159
[#1163]: https://github.com/trezor/trezor-firmware/pull/1163
[#1165]: https://github.com/trezor/trezor-firmware/pull/1165
[#1167]: https://github.com/trezor/trezor-firmware/pull/1167
[#1173]: https://github.com/trezor/trezor-firmware/pull/1173
[#1184]: https://github.com/trezor/trezor-firmware/pull/1184
[#1188]: https://github.com/trezor/trezor-firmware/pull/1188
[#1190]: https://github.com/trezor/trezor-firmware/pull/1190
[#1193]: https://github.com/trezor/trezor-firmware/pull/1193
[#1206]: https://github.com/trezor/trezor-firmware/pull/1206
[#1231]: https://github.com/trezor/trezor-firmware/pull/1231
[#1246]: https://github.com/trezor/trezor-firmware/pull/1246
[#1249]: https://github.com/trezor/trezor-firmware/pull/1249
[#1271]: https://github.com/trezor/trezor-firmware/pull/1271
[#1292]: https://github.com/trezor/trezor-firmware/pull/1292
[#1322]: https://github.com/trezor/trezor-firmware/pull/1322
[#1335]: https://github.com/trezor/trezor-firmware/pull/1335
[#1351]: https://github.com/trezor/trezor-firmware/pull/1351
[#1363]: https://github.com/trezor/trezor-firmware/pull/1363
[#1369]: https://github.com/trezor/trezor-firmware/pull/1369
[#1384]: https://github.com/trezor/trezor-firmware/pull/1384
[#1399]: https://github.com/trezor/trezor-firmware/pull/1399
[#1402]: https://github.com/trezor/trezor-firmware/pull/1402
[#1404]: https://github.com/trezor/trezor-firmware/pull/1404
[#1415]: https://github.com/trezor/trezor-firmware/pull/1415
[#1430]: https://github.com/trezor/trezor-firmware/pull/1430
[#1431]: https://github.com/trezor/trezor-firmware/pull/1431
[#1456]: https://github.com/trezor/trezor-firmware/pull/1456
[#1467]: https://github.com/trezor/trezor-firmware/pull/1467
[#1491]: https://github.com/trezor/trezor-firmware/pull/1491
[#1502]: https://github.com/trezor/trezor-firmware/pull/1502
[#1510]: https://github.com/trezor/trezor-firmware/pull/1510
[#1518]: https://github.com/trezor/trezor-firmware/pull/1518
[#1538]: https://github.com/trezor/trezor-firmware/pull/1538
[#1540]: https://github.com/trezor/trezor-firmware/pull/1540
[#1541]: https://github.com/trezor/trezor-firmware/pull/1541
[#1545]: https://github.com/trezor/trezor-firmware/pull/1545
[#1554]: https://github.com/trezor/trezor-firmware/pull/1554
[#1557]: https://github.com/trezor/trezor-firmware/pull/1557
[#1565]: https://github.com/trezor/trezor-firmware/pull/1565
[#1581]: https://github.com/trezor/trezor-firmware/pull/1581
[#1586]: https://github.com/trezor/trezor-firmware/pull/1586
[#1604]: https://github.com/trezor/trezor-firmware/pull/1604
[#1606]: https://github.com/trezor/trezor-firmware/pull/1606
[#1620]: https://github.com/trezor/trezor-firmware/pull/1620
[#1633]: https://github.com/trezor/trezor-firmware/pull/1633
[#1639]: https://github.com/trezor/trezor-firmware/pull/1639
[#1642]: https://github.com/trezor/trezor-firmware/pull/1642
[#1647]: https://github.com/trezor/trezor-firmware/pull/1647
[#1650]: https://github.com/trezor/trezor-firmware/pull/1650
[#1656]: https://github.com/trezor/trezor-firmware/pull/1656
[#1658]: https://github.com/trezor/trezor-firmware/pull/1658
[#1659]: https://github.com/trezor/trezor-firmware/pull/1659
[#1671]: https://github.com/trezor/trezor-firmware/pull/1671
[#1672]: https://github.com/trezor/trezor-firmware/pull/1672
[#1678]: https://github.com/trezor/trezor-firmware/pull/1678
[#1683]: https://github.com/trezor/trezor-firmware/pull/1683
[#1704]: https://github.com/trezor/trezor-firmware/pull/1704
[#1705]: https://github.com/trezor/trezor-firmware/pull/1705
[#1707]: https://github.com/trezor/trezor-firmware/pull/1707
[#1708]: https://github.com/trezor/trezor-firmware/pull/1708
[#1710]: https://github.com/trezor/trezor-firmware/pull/1710
[#1744]: https://github.com/trezor/trezor-firmware/pull/1744
[#1749]: https://github.com/trezor/trezor-firmware/pull/1749
[#1751]: https://github.com/trezor/trezor-firmware/pull/1751
[#1755]: https://github.com/trezor/trezor-firmware/pull/1755
[#1765]: https://github.com/trezor/trezor-firmware/pull/1765
[#1767]: https://github.com/trezor/trezor-firmware/pull/1767
[#1771]: https://github.com/trezor/trezor-firmware/pull/1771
[#1772]: https://github.com/trezor/trezor-firmware/pull/1772
[#1783]: https://github.com/trezor/trezor-firmware/pull/1783
[#1789]: https://github.com/trezor/trezor-firmware/pull/1789
[#1794]: https://github.com/trezor/trezor-firmware/pull/1794
[#1811]: https://github.com/trezor/trezor-firmware/pull/1811
[#1819]: https://github.com/trezor/trezor-firmware/pull/1819
[#1835]: https://github.com/trezor/trezor-firmware/pull/1835
[#1838]: https://github.com/trezor/trezor-firmware/pull/1838
[#1857]: https://github.com/trezor/trezor-firmware/pull/1857
[#1872]: https://github.com/trezor/trezor-firmware/pull/1872
[#1880]: https://github.com/trezor/trezor-firmware/pull/1880
[#1901]: https://github.com/trezor/trezor-firmware/pull/1901
[#1922]: https://github.com/trezor/trezor-firmware/pull/1922
[#1939]: https://github.com/trezor/trezor-firmware/pull/1939
[#1944]: https://github.com/trezor/trezor-firmware/pull/1944
[#2020]: https://github.com/trezor/trezor-firmware/pull/2020
[#2034]: https://github.com/trezor/trezor-firmware/pull/2034
[#2036]: https://github.com/trezor/trezor-firmware/pull/2036
[#2077]: https://github.com/trezor/trezor-firmware/pull/2077
[#2100]: https://github.com/trezor/trezor-firmware/pull/2100
[#2114]: https://github.com/trezor/trezor-firmware/pull/2114
[#2130]: https://github.com/trezor/trezor-firmware/pull/2130
[#2135]: https://github.com/trezor/trezor-firmware/pull/2135
[#2144]: https://github.com/trezor/trezor-firmware/pull/2144
[#2151]: https://github.com/trezor/trezor-firmware/pull/2151
[#2152]: https://github.com/trezor/trezor-firmware/pull/2152
[#2161]: https://github.com/trezor/trezor-firmware/pull/2161
[#2166]: https://github.com/trezor/trezor-firmware/pull/2166
[#2167]: https://github.com/trezor/trezor-firmware/pull/2167
[#2181]: https://github.com/trezor/trezor-firmware/pull/2181
[#2205]: https://github.com/trezor/trezor-firmware/pull/2205
[#2213]: https://github.com/trezor/trezor-firmware/pull/2213
[#2230]: https://github.com/trezor/trezor-firmware/pull/2230
[#2232]: https://github.com/trezor/trezor-firmware/pull/2232
[#2239]: https://github.com/trezor/trezor-firmware/pull/2239
[#2243]: https://github.com/trezor/trezor-firmware/pull/2243
[#2249]: https://github.com/trezor/trezor-firmware/pull/2249
[#2261]: https://github.com/trezor/trezor-firmware/pull/2261
[#2284]: https://github.com/trezor/trezor-firmware/pull/2284
[#2289]: https://github.com/trezor/trezor-firmware/pull/2289
[#2297]: https://github.com/trezor/trezor-firmware/pull/2297
[#2299]: https://github.com/trezor/trezor-firmware/pull/2299
[#2300]: https://github.com/trezor/trezor-firmware/pull/2300
[#2313]: https://github.com/trezor/trezor-firmware/pull/2313
[#2324]: https://github.com/trezor/trezor-firmware/pull/2324
[#2341]: https://github.com/trezor/trezor-firmware/pull/2341
[#2354]: https://github.com/trezor/trezor-firmware/pull/2354
[#2355]: https://github.com/trezor/trezor-firmware/pull/2355
[#2366]: https://github.com/trezor/trezor-firmware/pull/2366
[#2380]: https://github.com/trezor/trezor-firmware/pull/2380
[#2394]: https://github.com/trezor/trezor-firmware/pull/2394
[#2398]: https://github.com/trezor/trezor-firmware/pull/2398
[#2414]: https://github.com/trezor/trezor-firmware/pull/2414
[#2415]: https://github.com/trezor/trezor-firmware/pull/2415
[#2422]: https://github.com/trezor/trezor-firmware/pull/2422
[#2427]: https://github.com/trezor/trezor-firmware/pull/2427
[#2433]: https://github.com/trezor/trezor-firmware/pull/2433
[#2442]: https://github.com/trezor/trezor-firmware/pull/2442
[#2445]: https://github.com/trezor/trezor-firmware/pull/2445
[#2453]: https://github.com/trezor/trezor-firmware/pull/2453
[#2486]: https://github.com/trezor/trezor-firmware/pull/2486
[#2487]: https://github.com/trezor/trezor-firmware/pull/2487
[#2507]: https://github.com/trezor/trezor-firmware/pull/2507
[#2525]: https://github.com/trezor/trezor-firmware/pull/2525
[#2561]: https://github.com/trezor/trezor-firmware/pull/2561
[#2570]: https://github.com/trezor/trezor-firmware/pull/2570
[#2577]: https://github.com/trezor/trezor-firmware/pull/2577
[#2587]: https://github.com/trezor/trezor-firmware/pull/2587
[#2595]: https://github.com/trezor/trezor-firmware/pull/2595
[#2610]: https://github.com/trezor/trezor-firmware/pull/2610
[#2611]: https://github.com/trezor/trezor-firmware/pull/2611
[#2623]: https://github.com/trezor/trezor-firmware/pull/2623
[#2651]: https://github.com/trezor/trezor-firmware/pull/2651
[#2682]: https://github.com/trezor/trezor-firmware/pull/2682
[#2692]: https://github.com/trezor/trezor-firmware/pull/2692
[#2746]: https://github.com/trezor/trezor-firmware/pull/2746
[#2784]: https://github.com/trezor/trezor-firmware/pull/2784
[#2818]: https://github.com/trezor/trezor-firmware/pull/2818
[#2834]: https://github.com/trezor/trezor-firmware/pull/2834
[#2841]: https://github.com/trezor/trezor-firmware/pull/2841
[#2888]: https://github.com/trezor/trezor-firmware/pull/2888
[#2899]: https://github.com/trezor/trezor-firmware/pull/2899
[#2919]: https://github.com/trezor/trezor-firmware/pull/2919
[#2937]: https://github.com/trezor/trezor-firmware/pull/2937
[#2955]: https://github.com/trezor/trezor-firmware/pull/2955
[#2989]: https://github.com/trezor/trezor-firmware/pull/2989
[#3035]: https://github.com/trezor/trezor-firmware/pull/3035
[#3047]: https://github.com/trezor/trezor-firmware/pull/3047
[#3048]: https://github.com/trezor/trezor-firmware/pull/3048
[#3205]: https://github.com/trezor/trezor-firmware/pull/3205
[#3206]: https://github.com/trezor/trezor-firmware/pull/3206
[#3208]: https://github.com/trezor/trezor-firmware/pull/3208
[#3216]: https://github.com/trezor/trezor-firmware/pull/3216
[#3218]: https://github.com/trezor/trezor-firmware/pull/3218
[#3237]: https://github.com/trezor/trezor-firmware/pull/3237
[#3242]: https://github.com/trezor/trezor-firmware/pull/3242
[#3244]: https://github.com/trezor/trezor-firmware/pull/3244
[#3246]: https://github.com/trezor/trezor-firmware/pull/3246
[#3255]: https://github.com/trezor/trezor-firmware/pull/3255
[#3256]: https://github.com/trezor/trezor-firmware/pull/3256
[#3296]: https://github.com/trezor/trezor-firmware/pull/3296
[#3311]: https://github.com/trezor/trezor-firmware/pull/3311
[#3324]: https://github.com/trezor/trezor-firmware/pull/3324
[#3331]: https://github.com/trezor/trezor-firmware/pull/3331
[#3359]: https://github.com/trezor/trezor-firmware/pull/3359
[#3370]: https://github.com/trezor/trezor-firmware/pull/3370
[#3377]: https://github.com/trezor/trezor-firmware/pull/3377
[#3411]: https://github.com/trezor/trezor-firmware/pull/3411
[#3424]: https://github.com/trezor/trezor-firmware/pull/3424
[#3434]: https://github.com/trezor/trezor-firmware/pull/3434
[#3440]: https://github.com/trezor/trezor-firmware/pull/3440
[#3442]: https://github.com/trezor/trezor-firmware/pull/3442
[#3445]: https://github.com/trezor/trezor-firmware/pull/3445
[#3446]: https://github.com/trezor/trezor-firmware/pull/3446
[#3458]: https://github.com/trezor/trezor-firmware/pull/3458
[#3471]: https://github.com/trezor/trezor-firmware/pull/3471
[#3475]: https://github.com/trezor/trezor-firmware/pull/3475
[#3477]: https://github.com/trezor/trezor-firmware/pull/3477
[#3496]: https://github.com/trezor/trezor-firmware/pull/3496
[#3503]: https://github.com/trezor/trezor-firmware/pull/3503
[#3509]: https://github.com/trezor/trezor-firmware/pull/3509
[#3517]: https://github.com/trezor/trezor-firmware/pull/3517
[#3520]: https://github.com/trezor/trezor-firmware/pull/3520
[#3536]: https://github.com/trezor/trezor-firmware/pull/3536
[#3539]: https://github.com/trezor/trezor-firmware/pull/3539
[#3541]: https://github.com/trezor/trezor-firmware/pull/3541
[#3627]: https://github.com/trezor/trezor-firmware/pull/3627
[#3633]: https://github.com/trezor/trezor-firmware/pull/3633
[#3636]: https://github.com/trezor/trezor-firmware/pull/3636
[#3640]: https://github.com/trezor/trezor-firmware/pull/3640
[#3666]: https://github.com/trezor/trezor-firmware/pull/3666
[#3692]: https://github.com/trezor/trezor-firmware/pull/3692
[#3728]: https://github.com/trezor/trezor-firmware/pull/3728
[#3772]: https://github.com/trezor/trezor-firmware/pull/3772
[#3797]: https://github.com/trezor/trezor-firmware/pull/3797
[#3813]: https://github.com/trezor/trezor-firmware/pull/3813
[#3821]: https://github.com/trezor/trezor-firmware/pull/3821
[#3855]: https://github.com/trezor/trezor-firmware/pull/3855
[#3858]: https://github.com/trezor/trezor-firmware/pull/3858
[#3859]: https://github.com/trezor/trezor-firmware/pull/3859
[#3863]: https://github.com/trezor/trezor-firmware/pull/3863
[#3885]: https://github.com/trezor/trezor-firmware/pull/3885
[#3895]: https://github.com/trezor/trezor-firmware/pull/3895
[#3896]: https://github.com/trezor/trezor-firmware/pull/3896
[#3907]: https://github.com/trezor/trezor-firmware/pull/3907
[#3911]: https://github.com/trezor/trezor-firmware/pull/3911
[#3916]: https://github.com/trezor/trezor-firmware/pull/3916
[#3917]: https://github.com/trezor/trezor-firmware/pull/3917
[#3919]: https://github.com/trezor/trezor-firmware/pull/3919
[#3922]: https://github.com/trezor/trezor-firmware/pull/3922
[#3925]: https://github.com/trezor/trezor-firmware/pull/3925
[#3940]: https://github.com/trezor/trezor-firmware/pull/3940
[#3947]: https://github.com/trezor/trezor-firmware/pull/3947
[#3965]: https://github.com/trezor/trezor-firmware/pull/3965
[#3969]: https://github.com/trezor/trezor-firmware/pull/3969
[#3972]: https://github.com/trezor/trezor-firmware/pull/3972
[#3976]: https://github.com/trezor/trezor-firmware/pull/3976
[#3987]: https://github.com/trezor/trezor-firmware/pull/3987
[#3990]: https://github.com/trezor/trezor-firmware/pull/3990
[#3992]: https://github.com/trezor/trezor-firmware/pull/3992
[#4000]: https://github.com/trezor/trezor-firmware/pull/4000
[#4006]: https://github.com/trezor/trezor-firmware/pull/4006
[#4019]: https://github.com/trezor/trezor-firmware/pull/4019
[#4023]: https://github.com/trezor/trezor-firmware/pull/4023
[#4030]: https://github.com/trezor/trezor-firmware/pull/4030
[#4041]: https://github.com/trezor/trezor-firmware/pull/4041
[#4047]: https://github.com/trezor/trezor-firmware/pull/4047
[#4054]: https://github.com/trezor/trezor-firmware/pull/4054
[#4060]: https://github.com/trezor/trezor-firmware/pull/4060
[#4063]: https://github.com/trezor/trezor-firmware/pull/4063
[#4084]: https://github.com/trezor/trezor-firmware/pull/4084
[#4093]: https://github.com/trezor/trezor-firmware/pull/4093
[#4099]: https://github.com/trezor/trezor-firmware/pull/4099
[#4101]: https://github.com/trezor/trezor-firmware/pull/4101
[#4119]: https://github.com/trezor/trezor-firmware/pull/4119
[#4142]: https://github.com/trezor/trezor-firmware/pull/4142
[#4151]: https://github.com/trezor/trezor-firmware/pull/4151
[#4155]: https://github.com/trezor/trezor-firmware/pull/4155
[#4160]: https://github.com/trezor/trezor-firmware/pull/4160
[#4161]: https://github.com/trezor/trezor-firmware/pull/4161
[#4165]: https://github.com/trezor/trezor-firmware/pull/4165
[#4167]: https://github.com/trezor/trezor-firmware/pull/4167
[#4176]: https://github.com/trezor/trezor-firmware/pull/4176
[#4227]: https://github.com/trezor/trezor-firmware/pull/4227
[#4251]: https://github.com/trezor/trezor-firmware/pull/4251
[#4261]: https://github.com/trezor/trezor-firmware/pull/4261
[#4271]: https://github.com/trezor/trezor-firmware/pull/4271
[#4284]: https://github.com/trezor/trezor-firmware/pull/4284
[#4294]: https://github.com/trezor/trezor-firmware/pull/4294
[#4295]: https://github.com/trezor/trezor-firmware/pull/4295
[#4302]: https://github.com/trezor/trezor-firmware/pull/4302
[#4309]: https://github.com/trezor/trezor-firmware/pull/4309
[#4326]: https://github.com/trezor/trezor-firmware/pull/4326
[#4351]: https://github.com/trezor/trezor-firmware/pull/4351
[#4402]: https://github.com/trezor/trezor-firmware/pull/4402
[#4410]: https://github.com/trezor/trezor-firmware/pull/4410
[#4421]: https://github.com/trezor/trezor-firmware/pull/4421
[#4446]: https://github.com/trezor/trezor-firmware/pull/4446
[#4462]: https://github.com/trezor/trezor-firmware/pull/4462
[#4491]: https://github.com/trezor/trezor-firmware/pull/4491
[#4492]: https://github.com/trezor/trezor-firmware/pull/4492
[#4500]: https://github.com/trezor/trezor-firmware/pull/4500
[#4537]: https://github.com/trezor/trezor-firmware/pull/4537
[#4541]: https://github.com/trezor/trezor-firmware/pull/4541
[#4542]: https://github.com/trezor/trezor-firmware/pull/4542
[#4560]: https://github.com/trezor/trezor-firmware/pull/4560
[#4571]: https://github.com/trezor/trezor-firmware/pull/4571
[#4623]: https://github.com/trezor/trezor-firmware/pull/4623
[#4665]: https://github.com/trezor/trezor-firmware/pull/4665
[#4747]: https://github.com/trezor/trezor-firmware/pull/4747
[#4750]: https://github.com/trezor/trezor-firmware/pull/4750
[#4751]: https://github.com/trezor/trezor-firmware/pull/4751
[#4771]: https://github.com/trezor/trezor-firmware/pull/4771
[#4786]: https://github.com/trezor/trezor-firmware/pull/4786
[#4787]: https://github.com/trezor/trezor-firmware/pull/4787
[#4819]: https://github.com/trezor/trezor-firmware/pull/4819
[#4827]: https://github.com/trezor/trezor-firmware/pull/4827
[#4933]: https://github.com/trezor/trezor-firmware/pull/4933
[#4951]: https://github.com/trezor/trezor-firmware/pull/4951
[#4964]: https://github.com/trezor/trezor-firmware/pull/4964
[#4965]: https://github.com/trezor/trezor-firmware/pull/4965
[#4975]: https://github.com/trezor/trezor-firmware/pull/4975
[#5043]: https://github.com/trezor/trezor-firmware/pull/5043
[#5045]: https://github.com/trezor/trezor-firmware/pull/5045
[#5057]: https://github.com/trezor/trezor-firmware/pull/5057
[#5099]: https://github.com/trezor/trezor-firmware/pull/5099
[#5106]: https://github.com/trezor/trezor-firmware/pull/5106
[#5108]: https://github.com/trezor/trezor-firmware/pull/5108
[#5114]: https://github.com/trezor/trezor-firmware/pull/5114
[#5134]: https://github.com/trezor/trezor-firmware/pull/5134
[#5139]: https://github.com/trezor/trezor-firmware/pull/5139
[#5148]: https://github.com/trezor/trezor-firmware/pull/5148
[#5189]: https://github.com/trezor/trezor-firmware/pull/5189
[#5218]: https://github.com/trezor/trezor-firmware/pull/5218
[#5220]: https://github.com/trezor/trezor-firmware/pull/5220
[#5308]: https://github.com/trezor/trezor-firmware/pull/5308
[#5314]: https://github.com/trezor/trezor-firmware/pull/5314
[#5316]: https://github.com/trezor/trezor-firmware/pull/5316
[#5317]: https://github.com/trezor/trezor-firmware/pull/5317
[#5344]: https://github.com/trezor/trezor-firmware/pull/5344
[#5358]: https://github.com/trezor/trezor-firmware/pull/5358
[#5369]: https://github.com/trezor/trezor-firmware/pull/5369
[#5378]: https://github.com/trezor/trezor-firmware/pull/5378
[#5464]: https://github.com/trezor/trezor-firmware/pull/5464
[#5526]: https://github.com/trezor/trezor-firmware/pull/5526
[#5532]: https://github.com/trezor/trezor-firmware/pull/5532
[#5723]: https://github.com/trezor/trezor-firmware/pull/5723
[#5760]: https://github.com/trezor/trezor-firmware/pull/5760
[#5763]: https://github.com/trezor/trezor-firmware/pull/5763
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
[#6236]: https://github.com/trezor/trezor-firmware/pull/6236
[#6247]: https://github.com/trezor/trezor-firmware/pull/6247
[#6257]: https://github.com/trezor/trezor-firmware/pull/6257
[#6279]: https://github.com/trezor/trezor-firmware/pull/6279
[#6281]: https://github.com/trezor/trezor-firmware/pull/6281
[#6321]: https://github.com/trezor/trezor-firmware/pull/6321
[#6342]: https://github.com/trezor/trezor-firmware/pull/6342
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
[#6941]: https://github.com/trezor/trezor-firmware/pull/6941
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
[#7354]: https://github.com/trezor/trezor-firmware/pull/7354
[#7388]: https://github.com/trezor/trezor-firmware/pull/7388
[#7487]: https://github.com/trezor/trezor-firmware/pull/7487
[#7544]: https://github.com/trezor/trezor-firmware/pull/7544
[#7582]: https://github.com/trezor/trezor-firmware/pull/7582
[#7652]: https://github.com/trezor/trezor-firmware/pull/7652
[#7678]: https://github.com/trezor/trezor-firmware/pull/7678
[#7691]: https://github.com/trezor/trezor-firmware/pull/7691
[#7694]: https://github.com/trezor/trezor-firmware/pull/7694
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
