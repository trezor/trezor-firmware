from trezor import utils


def require_initialized() -> None:
    """Every WARD request needs a seed."""
    from apps.common.seed import raise_if_not_initialized

    raise_if_not_initialized()


def has_wm() -> bool:
    """Whether this firmware is deployed with a WARD Manager. Not in the MVP build
    (`--ward-without-wm`): a head is then never attested, the stored head is moved by
    `WardCatchUp` along this wallet's own chain, and writes derive from it."""
    return utils.USE_WARD_WM
