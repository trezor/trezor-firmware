# shellcheck shell=bash
# Runs sshd with the environment of the calling CI job, see action.yml.
#
# Built into the runner-ssh package by flake.nix (writeShellApplication),
# which adds the shebang, errexit/nounset/pipefail, puts the tools first in
# PATH and sets SSHD_NSS_WRAPPER_LIB. Inputs come from the environment:
#   SSHD_AUTHORIZED_KEYS  SSH public keys accepted for login
#   SSHD_MINUTES          how long to keep sshd running
#   SSHD_JOB_PATH         the job's PATH, for the SSH session

AUTHORIZED_KEYS=${SSHD_AUTHORIZED_KEYS:?}
MINUTES=${SSHD_MINUTES:-60}
TOR_BOOTSTRAP_TIMEOUT=120  # seconds to wait for Tor to connect to the network

# Take the first free port from 2222, in case its used by another program.
PORT=2222
while (: <>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; do PORT=$((PORT + 1)); done

D="$RUNNER_TEMP/ssh"
rm -rf "$D"
mkdir -p "$D/home"
umask 077

# Absolute paths: sshd re-executes itself, and the generated scripts below
# run with the SSH session's PATH.
SSHD=$(command -v sshd)
SH=$(command -v bash)

# A non-root sshd can only log in its own user, and the runner's system
# user may have nologin as its shell. Present sshd with a passwd entry of
# our own via nss_wrapper. Leaving out the "tty" group makes sshd chown the
# pty to our own group; the real tty group isn't mapped in the sandbox's
# user namespace (PrivateUsers=).
echo "runner:x:$(id -u):$(id -g)::$D/home:$D/shell" > "$D/passwd"
echo "runner:x:$(id -g):" > "$D/group"
NSS=(env "LD_PRELOAD=$SSHD_NSS_WRAPPER_LIB" "NSS_WRAPPER_PASSWD=$D/passwd" "NSS_WRAPPER_GROUP=$D/group")

# The login shell gets the job step's environment.
(
  PATH=${SSHD_JOB_PATH:-$PATH}
  unset SSHD_AUTHORIZED_KEYS SSHD_MINUTES SSHD_JOB_PATH SSHD_NSS_WRAPPER_LIB
  export -p
) | grep -vE '^declare -[a-zA-Z-]* (PWD|OLDPWD|SHLVL|TERM|_)(=|$)' > "$D/env.sh"
cat > "$D/shell" <<EOF
#!$SH
. "$D/env.sh"
cd "\$GITHUB_WORKSPACE"
exec "$SH" "\$@"
EOF
chmod 700 "$D/shell"

printf '%s\n' "$AUTHORIZED_KEYS" > "$D/authorized_keys"
"${NSS[@]}" ssh-keygen -q -t ed25519 -N '' -f "$D/host_key"

cat > "$D/sshd_config" <<EOF
ListenAddress 127.0.0.1:$PORT
HostKey $D/host_key
PidFile $D/sshd.pid
AuthorizedKeysFile $D/authorized_keys
AuthenticationMethods publickey
PasswordAuthentication no
KbdInteractiveAuthentication no
UsePAM no
StrictModes no
AllowUsers runner
PrintMotd no
PrintLastLog no
UseDNS no
LogLevel VERBOSE
Subsystem sftp internal-sftp
EOF

# Stopping sshd ends the action, open sessions are cut off when Tor stops.
STOP="$HOME/stop-ssh.sh"
cat > "$STOP" <<EOF
#!$SH
kill "\$(cat "$D/sshd.pid")" && echo "sshd stopped, the SSH server step is ending"
EOF
chmod 700 "$STOP"

# Single-hop mode is faster but not anonymous.
cat > "$D/torrc" <<EOF
DataDirectory $D/tor
SocksPort 0
HiddenServiceDir $D/onion
HiddenServicePort 22 127.0.0.1:$PORT
HiddenServiceNonAnonymousMode 1
HiddenServiceSingleHopMode 1
Log notice stdout
EOF
tor -f "$D/torrc" > "$D/tor.log" 2>&1 &
TOR_PID=$!
trap 'kill "$TOR_PID" 2>/dev/null; rm -f "$STOP"' EXIT
ONION=
for ((i = 0; i < TOR_BOOTSTRAP_TIMEOUT; i++)); do
  if grep -q 'Bootstrapped 100%' "$D/tor.log"; then
    ONION=$(cat "$D/onion/hostname")
    break
  fi
  kill -0 "$TOR_PID" 2>/dev/null || break
  sleep 1
done

echo "Runner:   ${RUNNER_NAME:-} ($(uname -n))"
echo "Host key: $("${NSS[@]}" ssh-keygen -lf "$D/host_key.pub")"
if [ -z "$ONION" ]; then
  cat "$D/tor.log"
  echo "::error::Tor onion service did not start"
  exit 1
fi
echo "Connect:  ssh -o ProxyCommand='nc -x localhost:9050 %h %p' runner@$ONION"
echo "Stop:     ~/stop-ssh.sh in the session, or cancel the workflow"

timeout "${MINUTES}m" "${NSS[@]}" "$SSHD" -D -e -f "$D/sshd_config" || echo "sshd exited with $?"
