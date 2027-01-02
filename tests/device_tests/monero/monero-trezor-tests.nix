# Monero's Trezor test suite (trezor_tests) from upstream master: the 0.18 releases
# lack the passphrase and PIN tests (monero-project/monero#8752). Once 0.19 is
# released we can override the nixpkgs package to reduce duplicated code.
{ lib, stdenv, fetchFromGitHub, cmake, pkg-config, python3
, rustPlatform, cargo, rustc
, boost, openssl, unbound
, zeromq, libsodium, hidapi
, libusb1, protobuf_21, udev, zlib
}:

stdenv.mkDerivation rec {
  pname = "monero-trezor-tests";
  version = "0.19-unstable-2026-12-30";

  # in-tree submodules (randomx, rapidjson, gtest, ...) and vendored trezor-common
  src = fetchFromGitHub {
    owner = "monero-project";
    repo = "monero";
    rev = "a9f6afe1de960868c6ca5c0bd256b63d8ab7a1ff";
    fetchSubmodules = true;
    hash = "sha256-CFtnKqEeYxxLI+8UEwuK+evgEA9k2J3dyoftkJJbkk4=";
  };

  # the FCMP++ library is built with cargo
  cargoRoot = "src/fcmp_pp/fcmp_pp_rust";
  cargoDeps = rustPlatform.fetchCargoVendor {
    inherit pname version src cargoRoot;
    hash = "sha256-Own65lCy8HFP+UelHlUZTrSv1cNN6TCw/dBA5aEBK9w=";
  };

  # python3 only for configuring tests/functional_tests
  nativeBuildInputs = [ cmake pkg-config python3 rustPlatform.cargoSetupHook cargo rustc ];

  buildInputs = [
    boost openssl unbound
    zeromq libsodium hidapi
    libusb1 protobuf_21 udev zlib
  ];

  # debug build includes the UDP transport for the emulator
  cmakeBuildType = "Debug";

  cmakeFlags = [
    "-DMANUAL_SUBMODULES=ON"
    "-DBUILD_TESTS=ON"
    "-DUSE_DEVICE_TREZOR=ON"
    "-DUSE_DEVICE_TREZOR_MANDATORY=ON"
    "-DTREZOR_DEBUG=ON"
    # debug build defaults to shared internal libraries, link them in instead
    "-DBUILD_SHARED_LIBS=OFF"
    "-DARCH=default"
  ];

  buildFlags = [ "trezor_tests" ];

  installPhase = ''
    runHook preInstall
    install -Dm755 tests/trezor/trezor_tests -t $out/bin
    runHook postInstall
  '';

  meta = with lib; {
    description = "Monero wallet tests against the Trezor emulator";
    homepage    = "https://github.com/monero-project/monero";
    license     = licenses.bsd3;
    platforms   = platforms.linux;
    mainProgram = "trezor_tests";
  };
}
