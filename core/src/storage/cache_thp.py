import builtins
from micropython import const
from typing import TYPE_CHECKING

from storage.cache_common import DataCache
from storage.cache_thp_keys import (
    APP_COMMON_AUTHORIZATION_TYPE,
    CACHE_ENCRYPTED_COUNT_THP,
    CHANNEL_ID,
    LAST_USAGE,
    SESSION_ID,
    SESSION_STATE,
)

if TYPE_CHECKING:
    from buffer_types import AnyBytes

# THP specific constants
_MAX_SESSIONS_COUNT = const(20)

_CHANNEL_ID_LENGTH = const(2)
_SESSION_ID_LENGTH = const(1)

_UNALLOCATED_STATE = const(0)
_ALLOCATED_STATE = const(1)
_SEEDLESS_STATE = const(2)
_WARD_SERVICE_STATE = const(3)


class SessionThpCache(DataCache):
    # The first fields in the `field_sizes` tuple are encrypted while the device is
    # locked. The rest of the fields are kept unencrypted.
    encrypted_count = CACHE_ENCRYPTED_COUNT_THP

    def __init__(self) -> None:
        from trezor import utils

        if utils.BITCOIN_ONLY:
            self.field_sizes = (
                # Fields that are encrypted under soft lock:
                64,  # APP_COMMON_SEED
                32,  # APP_COMMON_NONCE
                0,  # APP_CARDANO_ICARUS_SECRET (unused)
                0,  # APP_CARDANO_ICARUS_TREZOR_SECRET (unused)
                # Fields kept in plaintext:
                2,  # CHANNEL_ID
                1,  # SESSION_ID
                1,  # SESSION_STATE
                4,  # LAST_USAGE
                2,  # APP_COMMON_AUTHORIZATION_TYPE
                128,  # APP_COMMON_AUTHORIZATION_DATA
            )
        else:
            self.field_sizes = (
                # Fields that are encrypted under soft lock:
                64,  # APP_COMMON_SEED
                32,  # APP_COMMON_NONCE
                96,  # APP_CARDANO_ICARUS_SECRET
                96,  # APP_CARDANO_ICARUS_TREZOR_SECRET
                # Fields kept in plaintext:
                2,  # CHANNEL_ID
                1,  # SESSION_ID
                1,  # SESSION_STATE
                4,  # LAST_USAGE
                2,  # APP_COMMON_AUTHORIZATION_TYPE
                128,  # APP_COMMON_AUTHORIZATION_DATA
                0,  # APP_COMMON_DERIVE_CARDANO
                0,  # APP_MONERO_LIVE_REFRESH
                105,  # APP_WARD_SYNC
                1,  # APP_WARD_ONLINE
                77,  # APP_WARD_DEMOTION
                77,  # APP_WARD_WM_HEAD
                45,  # APP_WARD_PROVISIONAL
                69,  # APP_WARD_ROLL_FORWARD
                69,  # APP_WARD_RETRY
            )
        super().__init__()

    @property
    def session_id(self) -> bytes:
        return self.get(SESSION_ID) or b""

    @property
    def channel_id(self) -> bytes:
        return self.get(CHANNEL_ID) or b""

    @property
    def last_usage(self) -> int:
        return self.get_int(LAST_USAGE) or 0

    def clear(self) -> None:
        super().clear()

    def is_preauthorized(self) -> bool:
        return self.is_set(APP_COMMON_AUTHORIZATION_TYPE)


_SESSIONS: list[SessionThpCache] = []

# Last-used counter
_usage_counter = 0


def initialize() -> None:
    for _ in range(_MAX_SESSIONS_COUNT):
        _SESSIONS.append(SessionThpCache())


def get_sessions() -> list[SessionThpCache]:
    return _SESSIONS


def update_channel_last_used(channel_id: AnyBytes) -> None:
    from trezorthp import channel_update_last_usage

    channel_update_last_usage(int.from_bytes(channel_id, "big"))


def update_session_last_used(channel_id: AnyBytes, session_id: AnyBytes) -> None:
    update_channel_last_used(channel_id)  # update channel even if session is seedless
    for session in _SESSIONS:
        if session.channel_id == channel_id and session.session_id == session_id:
            session.set_int(LAST_USAGE, _get_usage_counter_and_increment())
            return


def get_allocated_session(
    channel_id: bytes, session_id: bytes
) -> SessionThpCache | None:
    index = get_allocated_session_index(channel_id, session_id)
    if index is None:
        return index
    return _SESSIONS[index]


def get_allocated_session_index(channel_id: bytes, session_id: bytes) -> int | None:
    """
    Finds and returns index of the first allocated session matching the given `channel_id`
    and `session_id`, or `None` if no match is found.

    Raises `Exception` if either channel_id or session_id has an invalid length.
    """
    if len(channel_id) != _CHANNEL_ID_LENGTH or len(session_id) != _SESSION_ID_LENGTH:
        raise ValueError("At least one of arguments has invalid length")

    for i in range(_MAX_SESSIONS_COUNT):
        if (
            _SESSIONS[i].get_int(SESSION_STATE, _UNALLOCATED_STATE)
            == _UNALLOCATED_STATE
        ):
            continue
        if _SESSIONS[i].channel_id != channel_id:
            continue
        if _SESSIONS[i].session_id != session_id:
            continue
        return i
    return None


def is_seedless_session(session_cache: SessionThpCache) -> bool:
    return session_cache.get_int(SESSION_STATE, _UNALLOCATED_STATE) == _SEEDLESS_STATE


def is_ward_service_session(session_cache: SessionThpCache) -> bool:
    return (
        session_cache.get_int(SESSION_STATE, _UNALLOCATED_STATE) == _WARD_SERVICE_STATE
    )


def create_ward_service_session(
    channel_id: bytes, session_id: bytes
) -> SessionThpCache:
    """Allocate the slot that holds the WARD service's state, deriving no seed.

    Separate from `create_or_replace_session` because that one is reached through
    `ThpCreateNewSession`, which derives and stores a wallet seed. The service must not have one:
    it is a transport peer, not a wallet, and everything it would need a seed for is derived by
    the workflow that calls it.
    """
    # AT MOST ONE, cleared before the new one is allocated. There is one service, so a second slot
    # could only come from a host opening the service repeatedly -- and since these slots are exempt
    # from eviction, letting them accumulate would let a host consume every session slot on the
    # device and leave `_get_least_recently_used_session` with nothing it is allowed to reuse.
    for existing in _SESSIONS:
        if is_ward_service_session(existing):
            clear_session(existing)

    session = create_or_replace_session(channel_id, session_id)
    session.set_int(SESSION_STATE, _WARD_SERVICE_STATE)
    return session


def create_or_replace_session(channel_id: bytes, session_id: bytes) -> SessionThpCache:
    index = get_allocated_session_index(channel_id, session_id)
    if index is None:
        index = _get_next_session_index()

    _SESSIONS[index].clear()
    _SESSIONS[index].set(CHANNEL_ID, channel_id)
    _SESSIONS[index].set(SESSION_ID, session_id)
    _SESSIONS[index].set_int(LAST_USAGE, _get_usage_counter_and_increment())
    update_channel_last_used(channel_id)

    _SESSIONS[index].set_int(SESSION_STATE, _ALLOCATED_STATE)
    return _SESSIONS[index]


def migrate_sessions(old_channel_id: bytes, new_channel_id: bytes) -> None:
    for session in _SESSIONS:
        if session.channel_id == old_channel_id:
            session.set(CHANNEL_ID, new_channel_id)


def _get_usage_counter_and_increment() -> int:
    global _usage_counter
    _usage_counter += 1
    return _usage_counter


def _get_next_session_index() -> int:
    idx = _get_unallocated_session_index()
    if idx is not None:
        return idx
    return _get_least_recently_used_session()


def _get_unallocated_session_index() -> int | None:
    for i in range(_MAX_SESSIONS_COUNT):
        if (
            _SESSIONS[i].get_int(SESSION_STATE, _UNALLOCATED_STATE)
            == _UNALLOCATED_STATE
        ):
            return i
    return None


def _get_least_recently_used_session() -> int:
    """The slot to reuse when every one is taken.

    THE WARD SERVICE SLOT IS EXEMPT. It is long-lived infrastructure rather than one host's
    conversation: it holds the pointer's target, so evicting it would leave a stored pointer aimed
    at a slot that now belongs to somebody else -- and the service is idle by nature, so it is
    exactly what "least recently used" would pick. It is also the least likely to be missed at the
    moment it is needed. Wallet sessions compete for the rest as before.
    """
    lru_counter = _usage_counter + 1
    # A candidate always exists: at most one slot is the service's (see
    # `create_ward_service_session`), so index 0 is only ever returned when it is a real choice.
    lru_item_index = 0
    for i in range(_MAX_SESSIONS_COUNT):
        if is_ward_service_session(_SESSIONS[i]):
            continue
        if _SESSIONS[i].last_usage < lru_counter:
            lru_counter = _SESSIONS[i].last_usage
            lru_item_index = i
    return lru_item_index


def get_int_all_sessions(key: int) -> builtins.set[int]:
    values = builtins.set()
    for session in _SESSIONS:
        encoded = session.get(key)
        if encoded is not None:
            values.add(int.from_bytes(encoded, "big"))
    return values


def clear_sessions_with_channel_id(channel_id: bytes) -> None:
    for session in _SESSIONS:
        if session.channel_id == channel_id:
            session.clear()


def clear_sessions_without_channel() -> None:
    from trezorthp import channel_is_open

    for session in _SESSIONS:
        if not channel_is_open(int.from_bytes(session.channel_id, "big")):
            session.clear()


def clear_session(session: SessionThpCache) -> None:
    for s in _SESSIONS:
        if s.channel_id == session.channel_id and s.session_id == session.session_id:
            session.clear()


def clear_all() -> None:
    for session in _SESSIONS:
        session.clear()

    from trezorthp import channel_close_all

    channel_close_all()


def clear_all_except_one_session_keys(excluded: tuple[AnyBytes, AnyBytes]) -> None:
    cid, sid = excluded

    from trezorthp import channel_close_all

    channel_close_all(exclude_channel_id=int.from_bytes(cid, "big"))

    for session in _SESSIONS:
        if session.channel_id != cid or session.session_id != sid:
            session.clear()
        else:
            s_last_usage = session.last_usage
            session.clear()
            session.set_int(LAST_USAGE, s_last_usage)


# Used to store single packet across loop restart when channel preemption happens.
class PreemptingPacket:
    MAX_PACKET_LEN = 244  # maximum packet len across all interface types

    def __init__(self) -> None:
        self.packet_buffer = bytearray(self.MAX_PACKET_LEN)
        self.reset()

    def reset(self) -> None:
        self.iface_num = None
        self.cid_hint = 0
        self.packet_len = 0

    def set(self, iface_num: int, cid_hint: int, packet_buffer: AnyBytes) -> bool:
        """Store packet across session restart.

        cid_hint = channel_id | ((buffer_hint//8) << 16),
        see InterfaceContext.read_packet_for_channel

        Returns False if a packet is already stored (possibly by other interface).
        """
        assert len(packet_buffer) <= self.MAX_PACKET_LEN
        if self.iface_num is not None:
            return False
        self.iface_num = iface_num
        self.cid_hint = cid_hint
        self.packet_len = len(packet_buffer)
        self.packet_buffer[: self.packet_len] = packet_buffer
        return True

    def get(self, iface_num: int) -> tuple[int, memoryview] | None:
        """
        Take the packet if there is one, return None otherwise. The returned
        memoryview must be processed before `set()` overwrites the contents.
        """
        if self.iface_num != iface_num:
            return None
        res = (self.cid_hint, memoryview(self.packet_buffer)[: self.packet_len])
        self.reset()
        return res


PREEMPTING_PACKET = PreemptingPacket()
