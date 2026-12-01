from micropython import const

from trezor import utils

if not utils.USE_THP:
    # Number of encrypted cache entries (see below)
    CACHE_ENCRYPTED_COUNT_CODEC = const(4)

    # Traditional cache keys, encrypted ones first
    APP_COMMON_SEED = const(0)
    APP_COMMON_NONCE = const(1)
    if not utils.BITCOIN_ONLY:
        APP_CARDANO_ICARUS_SECRET = const(2)
        APP_CARDANO_ICARUS_TREZOR_SECRET = const(3)

    # non-encrypted keys
    APP_COMMON_AUTHORIZATION_TYPE = const(4)
    APP_COMMON_AUTHORIZATION_DATA = const(5)
    if not utils.BITCOIN_ONLY:
        APP_COMMON_DERIVE_CARDANO = const(6)
        APP_MONERO_LIVE_REFRESH = const(7)
        APP_WARD_SYNC = const(8)
        APP_WARD_ONLINE = const(9)
        APP_WARD_DEMOTION = const(10)
        APP_WARD_WM_HEAD = const(11)
        APP_WARD_PROVISIONAL = const(12)
        APP_WARD_ROLL_FORWARD = const(13)
        APP_WARD_RETRY = const(14)
