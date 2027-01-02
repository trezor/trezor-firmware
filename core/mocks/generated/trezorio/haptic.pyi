from typing import *
from buffer_types import *


# upymod/modtrezorio/modtrezorio-haptic.h
def haptic_set_enabled(enable: bool) -> None:
    """
    Enable/Disable the haptic feedback.
    """


# upymod/modtrezorio/modtrezorio-haptic.h
def haptic_play(effect: int) -> None:
    """
    Play a haptic effect with the given number.
    """


# upymod/modtrezorio/modtrezorio-haptic.h
def haptic_play_custom(amplitude_pct: int, duration_ms: int) -> None:
    """
    Play a haptic pulse with the given amplitude (in percent) and duration
    (in milliseconds).
    """
