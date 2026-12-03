{
  description = "SSH server for debugging CI jobs, used by the runner-ssh action";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs =
    { self, nixpkgs }:
    let
      forAllSystems =
        f:
        nixpkgs.lib.genAttrs [ "x86_64-linux" "aarch64-linux" ] (
          system: f nixpkgs.legacyPackages.${system}
        );
    in
    {
      # sshd.sh with its tools in PATH, shellchecked at build time
      packages = forAllSystems (pkgs: {
        default = pkgs.writeShellApplication {
          name = "runner-ssh";
          runtimeInputs = with pkgs; [
            bashInteractive # first, so that `command -v bash` finds it
            coreutils
            gnugrep
            openssh
            tor
          ];
          runtimeEnv.SSHD_NSS_WRAPPER_LIB = "${pkgs.nss_wrapper}/lib/libnss_wrapper.so";
          text = builtins.readFile ./sshd.sh;
        };
      });
    };
}
