from micropython import const

from trezor import utils

if utils.USE_THP:
    # Cache keys for THP session
    CHANNEL_ID = const(0)
    SESSION_ID = const(1)
    SESSION_STATE = const(2)
    LAST_USAGE = const(3)
    APP_COMMON_SEED = const(4)
    APP_COMMON_AUTHORIZATION_TYPE = const(5)
    APP_COMMON_AUTHORIZATION_DATA = const(6)
    APP_COMMON_NONCE = const(7)
    if not utils.BITCOIN_ONLY:
        APP_COMMON_DERIVE_CARDANO = const(8)
        APP_CARDANO_ICARUS_SECRET = const(9)
        APP_CARDANO_ICARUS_TREZOR_SECRET = const(10)
        APP_MONERO_LIVE_REFRESH = const(11)
        APP_WARD_SYNC = const(12)
        APP_WARD_ONLINE = const(13)
        APP_WARD_DEMOTION = const(14)
        APP_WARD_WM_HEAD = const(15)
        APP_WARD_PROVISIONAL = const(16)
        APP_WARD_ROLL_FORWARD = const(17)
        APP_WARD_RETRY = const(18)
