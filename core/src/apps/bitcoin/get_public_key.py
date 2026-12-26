from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.crypto import bip32
    from trezor.enums import InputScriptType
    from trezor.messages import GetPublicKey, PublicKey
    from trezor.protobuf import MessageType

    from apps.common.keychain import Keychain


async def get_public_key(
    msg: GetPublicKey,
    auth_msg: MessageType | None = None,
    keychain: Keychain | None = None,
) -> PublicKey:
    from trezor import TR, wire
    from trezor.enums import InputScriptType
    from trezor.messages import HDNodeType, PublicKey, UnlockPath

    from apps.common import coininfo, lock_manager, paths
    from apps.common.keychain import ForbiddenKeyPath, get_keychain

    from .keychain import is_bip48_segwit_account

    lock_manager.touch_idle_timer_if_ble()

    coin_name = msg.coin_name or "Bitcoin"
    script_type = msg.script_type or InputScriptType.SPENDADDRESS
    coin = coininfo.by_name(coin_name)
    curve_name = msg.ecdsa_curve_name or coin.curve_name
    address_n = msg.address_n  # local_cache_attribute
    ignore_xpub_magic = msg.ignore_xpub_magic  # local_cache_attribute
    xpub_magic = coin.xpub_magic  # local_cache_attribute

    if msg.show_display and curve_name != coin.curve_name:
        raise wire.DataError("Mismatched curve")

    if paths.requires_unlock(address_n):
        if not UnlockPath.is_type_of(auth_msg):
            raise ForbiddenKeyPath()

        # Verify that the desired path lies in the unlocked subtree.
        if auth_msg.address_n != address_n[: len(auth_msg.address_n)]:
            raise ForbiddenKeyPath()

    if not keychain:
        keychain = await get_keychain(curve_name, [paths.AlwaysMatchingSchema])

    await paths.validate_xpub_export(address_n)

    node = keychain.derive(address_n)
    # BIP-48 SegWit account nodes are multisig cosigner keys
    multisig = is_bip48_segwit_account(coin, address_n, script_type)

    if (
        script_type
        in (
            InputScriptType.SPENDADDRESS,
            InputScriptType.SPENDMULTISIG,
            InputScriptType.SPENDTAPROOT,
        )
        and xpub_magic is not None
    ):
        node_xpub = node.serialize_public(xpub_magic)
    elif (
        coin.segwit
        and script_type == InputScriptType.SPENDP2SHWITNESS
        and (ignore_xpub_magic or coin.xpub_magic_segwit_p2sh is not None)
    ):
        assert coin.xpub_magic_segwit_p2sh is not None
        node_xpub = node.serialize_public(
            xpub_magic if ignore_xpub_magic else coin.xpub_magic_segwit_p2sh
        )
    elif (
        coin.segwit
        and script_type == InputScriptType.SPENDWITNESS
        and (ignore_xpub_magic or coin.xpub_magic_segwit_native is not None)
    ):
        assert coin.xpub_magic_segwit_native is not None
        node_xpub = node.serialize_public(
            xpub_magic if ignore_xpub_magic else coin.xpub_magic_segwit_native
        )
    else:
        raise wire.DataError("Invalid combination of coin and script_type")

    if multisig and not ignore_xpub_magic:
        magic = (
            coin.xpub_magic_multisig_segwit_native
            if script_type == InputScriptType.SPENDWITNESS
            else coin.xpub_magic_multisig_segwit_p2sh
        )
        if magic is not None:
            node_xpub = node.serialize_public(magic)

    pubkey = node.public_key()
    # For curve25519 and ed25519, the public key has the prefix 0x00, as specified by SLIP-10. However, since this prefix is non-standard, it may be removed in the future.
    node_type = HDNodeType(
        depth=node.depth(),
        child_num=node.child_num(),
        fingerprint=node.fingerprint(),
        chain_code=node.chain_code(),
        public_key=pubkey,
    )
    # a single-key descriptor would misdescribe a cosigner key
    descriptor = (
        None
        if multisig
        else _xpub_descriptor(
            node, xpub_magic, address_n, script_type, keychain.root_fingerprint()
        )
    )

    if msg.show_display:
        from trezor.ui.layouts import confirm_path_warning, show_pubkey

        from apps.common.paths import address_n_to_str

        from .keychain import (
            address_n_to_name,
            validate_xpub_path_against_script_type,
        )

        path = address_n_to_str(address_n)
        path_warning = not validate_xpub_path_against_script_type(
            coin, address_n, script_type
        )
        account_name = address_n_to_name(
            coin, address_n, script_type, export_point=True
        )
        if path_warning:
            await confirm_path_warning(path)
        if account_name is None:
            account = None
        elif account_name == "":
            account = coin.coin_shortcut
        else:
            account = f"{coin.coin_shortcut} {account_name}"
        show_xpub = node_xpub
        if script_type == InputScriptType.SPENDTAPROOT and descriptor is not None:
            show_xpub = descriptor
        await show_pubkey(
            show_xpub,
            TR.address__xpub,
            account=account,
            path=path,
            mismatch_title=TR.addr_mismatch__xpub_mismatch,
            warning=(TR.addr_mismatch__wrong_derivation_path if path_warning else None),
            br_name="show_xpub",
        )

    return PublicKey(
        node=node_type,
        xpub=node_xpub,
        root_fingerprint=keychain.root_fingerprint(),
        descriptor=descriptor,
    )


def _xpub_descriptor(
    node: bip32.HDNode,
    xpub_magic: int,
    address_n: list[int],
    script_type: InputScriptType,
    fingerprint: int,
) -> str | None:
    from trezor.enums import InputScriptType

    from apps.common import paths

    from .common import descriptor_checksum

    if script_type == InputScriptType.SPENDADDRESS:
        fmt = "pkh({})"
    elif script_type == InputScriptType.SPENDP2SHWITNESS:
        fmt = "sh(wpkh({}))"
    elif script_type == InputScriptType.SPENDWITNESS:
        fmt = "wpkh({})"
    elif script_type == InputScriptType.SPENDTAPROOT:
        fmt = "tr({})"
    else:
        return None

    # always ignore script-dependent xpub magic for descriptors
    xpub = node.serialize_public(xpub_magic)

    prefix = f"{fingerprint:08x}"
    path = paths.address_n_to_str(address_n, prefix=prefix).replace("'", "h")
    inner = f"[{path}]{xpub}/<0;1>/*"
    descriptor = fmt.format(inner)
    checksum = descriptor_checksum(descriptor)
    return f"{descriptor}#{checksum}"
