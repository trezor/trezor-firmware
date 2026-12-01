# Monero's Trezor test suite (trezor_tests) from ph4r05's fork, based on
# nixpkgs' monero-cli 0.18.3.1 (nixpkgs commit 7c2bcf14b504).
#
#   nix build .#monero-trezor-tests  # from the repository root
{ lib, stdenv, fetchFromGitHub, cmake, pkg-config
, boost183, openssl, unbound
, zeromq, readline, libsodium, hidapi
, libusb1, protobuf_21, python3, udev, gtest, zlib
}:

stdenv.mkDerivation rec {
  pname = "monero-trezor-tests";
  version = "0.18.3.1-dev-tests-u20.04-02";

  # in-tree submodules (randomx, miniupnp, ...) as in docker/tests/Dockerfile,
  # no need for nixpkgs' use-system-libraries.patch
  src = fetchFromGitHub {
    owner = "ph4r05";
    repo = "monero";
    rev = "v${version}";
    fetchSubmodules = true;
    hash = "sha256-JK3L+7jf+vPwCwWO5U+RZGNDyiLwFlRueNikxPlS4is=";
  };

  nativeBuildInputs = [ cmake pkg-config python3 ];

  buildInputs = [
    boost183 openssl unbound
    zeromq readline
    libsodium hidapi
    libusb1 protobuf_21 udev gtest zlib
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
    "-DReadline_ROOT_DIR=${readline.dev}"
  ];

  buildFlags = [ "trezor_tests" ];

  installPhase = ''
    runHook preInstall
    install -Dm755 tests/trezor/trezor_tests -t $out/bin
    runHook postInstall
  '';

  meta = with lib; {
    description = "Monero wallet tests against the Trezor emulator";
    homepage    = "https://github.com/ph4r05/monero";
    license     = licenses.bsd3;
    platforms   = platforms.linux;
    mainProgram = "trezor_tests";
  };
}
