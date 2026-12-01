from micropython import const

from trezor import utils

if utils.USE_THP:
    # Number of encrypted cache entries (see below)
    CACHE_ENCRYPTED_COUNT_THP = const(4)

    # Cache keys for THP session, encrypted ones first
    APP_COMMON_SEED = const(0)
    APP_COMMON_NONCE = const(1)
    if not utils.BITCOIN_ONLY:
        APP_CARDANO_ICARUS_SECRET = const(2)
        APP_CARDANO_ICARUS_TREZOR_SECRET = const(3)

    # non-encrypted keys
    CHANNEL_ID = const(4)
    SESSION_ID = const(5)
    SESSION_STATE = const(6)
    LAST_USAGE = const(7)
    APP_COMMON_AUTHORIZATION_TYPE = const(8)
    APP_COMMON_AUTHORIZATION_DATA = const(9)
    if not utils.BITCOIN_ONLY:
        APP_COMMON_DERIVE_CARDANO = const(10)
        APP_MONERO_LIVE_REFRESH = const(11)
        APP_WARD_SYNC = const(12)
        APP_WARD_ONLINE = const(13)
        APP_WARD_DEMOTION = const(14)
        APP_WARD_WM_HEAD = const(15)
        APP_WARD_PROVISIONAL = const(16)
        APP_WARD_ROLL_FORWARD = const(17)
        APP_WARD_RETRY = const(18)
