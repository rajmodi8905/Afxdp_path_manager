#!/bin/bash
# Temporary, least-privilege sudo for the PR #1 end-to-end hardware review.
#
# Run ONLY through the reviewed one-line command (it copies this file to a
# root-only location and checks its SHA-256 before executing it).
#
# What it installs (and nothing else):
#   /opt/pr1-e2e/                     root-owned, read-only snapshot: wrapper, harness, binaries, configs
#   /var/lib/pr1-e2e/bench/results/   root-owned results directory (world-readable, so results can be copied out)
#   /etc/sudoers.d/90-pr1-e2e         ONE rule: user may run /opt/pr1-e2e/sbin/pr1-e2e (fixed subcommands)
#                                     as root, NOPASSWD, with NOTAFTER=<now + 6 h> enforced by sudo itself
#   /etc/systemd/system/pr1-e2e-revoke.{service,timer}
#                                     persistent timer (survives reboot) that deletes the rule and snapshot
#   /usr/local/sbin/pr1-e2e-revoke    root-owned revoke script used by the timer and for manual revocation
#
# Expiry is enforced three independent ways: sudo NOTAFTER (works across reboots, no timer needed),
# the wrapper's own expiry check, and the persistent revoke timer that removes the files.
# The sudo rule is installed LAST, only after everything else (including the timer) is verified;
# any failure before that rolls back and leaves no passwordless permission behind.

set -Eeuo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
export LC_ALL=C

# ---- reviewed parameters (filled in when the bundle is built) --------------
USER_NAME='raj.modi'
BUNDLE_SRC='/home/raj.modi/pr1-e2e/bundle.tar'
BUNDLE_SHA256='d7bf9483aca7de318b7407f08b57116227d9e6965a047e3ee2d1bccdefa9ce86'
HOURS=6
# ---------------------------------------------------------------------------

OPT=/opt/pr1-e2e
RESULTS=/var/lib/pr1-e2e
RULE=/etc/sudoers.d/90-pr1-e2e
UNIT_DIR=/etc/systemd/system
REVOKE=/usr/local/sbin/pr1-e2e-revoke
WORK=''
installed_rule=0

die() { echo "pr1-e2e setup: $*" >&2; exit 1; }

rollback() {
    local status=$?
    trap - ERR EXIT
    if (( status != 0 )); then
        echo "pr1-e2e setup FAILED (status $status); rolling back. No passwordless sudo is left enabled." >&2
        rm -f "$RULE"
        systemctl disable --now pr1-e2e-revoke.timer >/dev/null 2>&1 || true
        rm -f "$UNIT_DIR/pr1-e2e-revoke.service" "$UNIT_DIR/pr1-e2e-revoke.timer" "$REVOKE"
        systemctl daemon-reload >/dev/null 2>&1 || true
        rm -rf "$OPT" "$OPT.new"
        # Final guard: the rule must not exist and sudoers must still parse.
        [[ ! -e $RULE ]] || echo "WARNING: could not remove $RULE; delete it manually" >&2
        visudo -c >/dev/null || echo "WARNING: visudo -c fails; inspect /etc/sudoers.d" >&2
    fi
    [[ -n $WORK ]] && rm -rf "$WORK"
    exit "$status"
}
trap rollback ERR EXIT

# ---- 0. preconditions -------------------------------------------------------
(( EUID == 0 )) || die 'must run as root'
[[ $BUNDLE_SHA256 =~ ^[0-9a-f]{64}$ ]] || die 'bundle hash placeholder not filled in'
id -u "$USER_NAME" >/dev/null || die "no such user $USER_NAME"
grep -Eq '^[@#]includedir[[:space:]]+/etc/sudoers.d[[:space:]]*$' /etc/sudoers || die '/etc/sudoers does not include /etc/sudoers.d'
visudo -c >/dev/null || die 'existing sudoers configuration does not validate; refusing to touch it'
for path in "$RULE" "$OPT" "$REVOKE" "$UNIT_DIR/pr1-e2e-revoke.timer" "$UNIT_DIR/pr1-e2e-revoke.service"; do
    [[ ! -e $path ]] || die "$path already exists; run the revoke command first"
done
[[ $(ps -p 1 -o comm=) == systemd ]] || die 'systemd is not PID 1; the persistent revoke timer needs it'
timedatectl show -p NTPSynchronized --value 2>/dev/null | grep -qx yes || \
    echo 'NOTE: system clock is not NTP-synchronized; expiry uses the system clock.' >&2

# Parent directories of everything privileged must be root-owned and not group/other-writable.
check_parents() {
    local p=$1
    while [[ $p != / ]]; do
        p=$(dirname "$p")
        [[ $(stat -c '%u' "$p") == 0 ]] || die "$p is not owned by root"
        (( ( 0$(stat -c '%a' "$p") & 022 ) == 0 )) || die "$p is group/other-writable"
    done
}
check_parents "$OPT"; check_parents "$RESULTS"; check_parents "$REVOKE"; check_parents "$RULE"

EXPIRES_EPOCH=$(( $(date -u +%s) + HOURS * 3600 ))
NOTAFTER=$(date -u -d "@$EXPIRES_EPOCH" +%Y%m%d%H%M%SZ)
ONCALENDAR=$(date -u -d "@$EXPIRES_EPOCH" '+%Y-%m-%d %H:%M:%S UTC')

# ---- 1. snapshot the bundle into a root-only directory and verify it -------
WORK=$(mktemp -d /root/pr1-e2e-setup.XXXXXX)
install -m 0600 -o root -g root "$BUNDLE_SRC" "$WORK/bundle.tar"     # copy first: no TOCTOU on the user's file
echo "$BUNDLE_SHA256  $WORK/bundle.tar" | sha256sum -c --quiet - || die 'bundle SHA-256 mismatch'

# Only plain files, directories and symlinks with safe relative names are allowed
# (no hard links, devices, FIFOs). Symlinks are checked after extraction.
tar -tvf "$WORK/bundle.tar" | awk '{print substr($1,1,1)}' | sort -u | grep -vqE '^[-dl]$' && \
    die 'bundle contains hard links, devices or other special entries'
tar -tf "$WORK/bundle.tar" | grep -Eq '(^/|(^|/)\.\.(/|$))' && die 'bundle contains unsafe paths'

umask 022
mkdir -m 0755 "$OPT.new"
tar -xf "$WORK/bundle.tar" -C "$OPT.new" --no-same-owner --no-same-permissions --no-overwrite-dir
chown -R -h root:root "$OPT.new"
chmod -R u+rwX,go+rX,go-w "$OPT.new"
[[ -f $OPT.new/sbin/pr1-e2e && -f $OPT.new/MANIFEST.sha256 ]] || die 'bundle layout is wrong'
[[ -f $OPT.new/MANIFEST.links ]] || die 'bundle has no MANIFEST.links'
( cd "$OPT.new" && sha256sum -c --quiet MANIFEST.sha256 ) || die 'bundle MANIFEST check failed'
# Every file in the snapshot must be listed in the manifest (nothing extra slipped in).
diff <(cd "$OPT.new" && find . -type f ! -name MANIFEST.sha256 ! -name MANIFEST.links | sed 's|^\./||' | sort) \
     <(awk '{print $2}' "$OPT.new/MANIFEST.sha256" | sed 's|^\./||' | sort) >/dev/null || die 'unlisted files in bundle'
# Symlinks: exactly the listed ones, each relative and resolving inside the snapshot.
diff <(cd "$OPT.new" && find . -type l -printf '%p -> %l\n' | sort) <(sort "$OPT.new/MANIFEST.links") >/dev/null \
    || die 'bundle symlinks differ from MANIFEST.links'
while IFS= read -r -d '' link; do
    target=$(readlink "$link")
    [[ $target != /* ]] || die "absolute symlink in bundle: $link"
    resolved=$(realpath -m -- "$link")
    [[ $resolved == "$OPT.new"/* ]] || die "symlink escapes the bundle: $link -> $target"
done < <(find "$OPT.new" -type l -print0)
chmod 0755 "$OPT.new/sbin/pr1-e2e"

# ELF files must not load libraries from anywhere a user can write.
while IFS= read -r -d '' f; do
    if [[ $(head -c4 "$f" | od -An -tx1 | tr -d ' \n') == 7f454c46 ]]; then
        # Only $ORIGIN-relative library search paths (they resolve inside this root-owned snapshot).
        readelf -d "$f" 2>/dev/null | sed -n 's/.*(\(RPATH\|RUNPATH\)).*\[\(.*\)\]/\2/p' | tr ':' '\n' | grep -v '^$' \
            | grep -qv '^\$ORIGIN\(/\|$\)' && die "ELF has a non-\$ORIGIN RPATH/RUNPATH: $f"
        # ldd may execute the binary, so resolve libraries as the unprivileged 'nobody' user.
        # Resolve exactly as jobs will: the bundle's lib/ first (fixed LD_LIBRARY_PATH in the wrapper).
        if runuser -u nobody -- env LD_LIBRARY_PATH="$OPT.new/lib" ldd "$f" >/dev/null 2>&1; then
            runuser -u nobody -- env LD_LIBRARY_PATH="$OPT.new/lib" ldd "$f" | awk '/=>/ {print $3}' | grep -v '^$' | while read -r lib; do
                case $(readlink -f "$lib") in
                    /lib/*|/usr/lib/*|/lib64/*|/usr/lib64/*|"$OPT.new"/*) ;;
                    *) die "ELF $f loads library outside root-owned system dirs: $lib" ;;
                esac
            done
        fi
    fi
done < <(find "$OPT.new" -type f -print0)

# Nothing in the snapshot may be writable or owned by anyone but root.
[[ -z $(find "$OPT.new" \( ! -user root -o ! -group root -o \( ! -type l -perm /022 \) \) -print -quit) ]] || \
    die 'snapshot has non-root ownership or group/other-writable files'

printf '%s\n' "$EXPIRES_EPOCH" > "$OPT.new/etc/expires-epoch"
chmod 0644 "$OPT.new/etc/expires-epoch"
mv -T "$OPT.new" "$OPT"

# The harness only accepts result paths whose real path contains /bench/results/.
install -d -m 0755 -o root -g root "$RESULTS" "$RESULTS/bench" "$RESULTS/bench/results" "$RESULTS/bench/results/gate-logs"
# Harness and gate output roots point at the root-owned results directory (created after all checks).
[[ ! -e $OPT/harness/bench/results ]] || die 'bundle must not contain harness/bench/results'
ln -sT "$RESULTS/bench/results" "$OPT/harness/bench/results"
for build in impl-release impl-validation; do
    [[ ! -e $OPT/$build/logs ]] || die "bundle must not contain $build/logs"
    ln -sT "$RESULTS/bench/results/gate-logs" "$OPT/$build/logs"
done

# ---- 2. revoke script + persistent timer (must work before any rule exists) -
install -m 0755 -o root -g root "$OPT/sbin/pr1-e2e-revoke" "$REVOKE"
cat > "$UNIT_DIR/pr1-e2e-revoke.service" <<EOF
[Unit]
Description=Revoke temporary PR #1 end-to-end sudo permissions

[Service]
Type=oneshot
ExecStart=$REVOKE
EOF
cat > "$UNIT_DIR/pr1-e2e-revoke.timer" <<EOF
[Unit]
Description=Revoke temporary PR #1 end-to-end sudo permissions at expiry

[Timer]
OnCalendar=$ONCALENDAR
Persistent=true
AccuracySec=1s

[Install]
WantedBy=timers.target
EOF
chmod 0644 "$UNIT_DIR/pr1-e2e-revoke.service" "$UNIT_DIR/pr1-e2e-revoke.timer"
systemd-analyze verify "$UNIT_DIR/pr1-e2e-revoke.service" "$UNIT_DIR/pr1-e2e-revoke.timer" >/dev/null 2>&1 || \
    die 'systemd units do not verify'
systemctl daemon-reload
systemctl enable --now pr1-e2e-revoke.timer
systemctl is-enabled --quiet pr1-e2e-revoke.timer || die 'revoke timer not enabled'
systemctl is-active --quiet pr1-e2e-revoke.timer || die 'revoke timer not active'

# ---- 3. the sudo rule: validated alone, then installed, then whole config ---
cp "$OPT/etc/sudoers.template" "$WORK/rule"
sed -i -e "s/@USER@/$USER_NAME/g" -e "s/@NOTAFTER@/$NOTAFTER/g" "$WORK/rule"
grep -q '@' "$WORK/rule" && die 'unfilled placeholder in sudoers rule'
visudo -cf "$WORK/rule" >/dev/null || die 'new sudoers rule does not validate'
install -m 0440 -o root -g root "$WORK/rule" "$RULE"
installed_rule=1
visudo -c >/dev/null || die 'full sudoers configuration does not validate with the new rule'

trap - ERR
echo
echo "Installed. Expires: $NOTAFTER (sudo NOTAFTER), revoke timer: $ONCALENDAR"
echo "Granted rule:"
sed 's/^/    /' "$RULE"
echo
echo "Verify any time:   sudo -l -U $USER_NAME | sed -n '/pr1-e2e/p'; systemctl list-timers pr1-e2e-revoke.timer"
echo "Revoke now:        sudo $REVOKE"
