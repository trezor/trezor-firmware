from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import ExtAppEnvInfo, GetExtAppEnvInfo

# SDK versions (major, minor) of the apps this firmware runs
# - keep in sync with `sdk-version` in sdk/crates/trezor-app-sdk/Cargo.toml
SDK_VERSIONS = ((0, 1),)


async def get_env_info(msg: GetExtAppEnvInfo) -> ExtAppEnvInfo:
    """Report the environment external apps run in"""
    from trezor import app
    from trezor.messages import ExtAppEnvInfo, ExtAppSdkVersion

    return ExtAppEnvInfo(
        abi_platform=app.ABI_PLATFORM,
        abi_version=app.ABI_VERSION,
        sdk_versions=[
            ExtAppSdkVersion(major=major, minor=minor) for major, minor in SDK_VERSIONS
        ],
    )
