#!/usr/bin/env bash
# Runs on the VPS. "check" is read-only and needs no privileges.
# Removals below use literal paths so an empty variable can never widen them.
set -euo pipefail
umask 022
export LC_ALL=C DEBIAN_FRONTEND=noninteractive
# Never restart services that belong to someone else after a package install.
export NEEDRESTART_MODE=l NEEDRESTART_SUSPEND=1

API_USER=forge-ci
RUN_USER=forge-runner
TUNNEL_USER=forge-tunnel
PORT=8420
OPT=/opt/forge-ci
ETC=/etc/forge-ci
DATA=/var/lib/forge-ci
STORE=/var/lib/forge-ci-worker
TUNNEL=/var/lib/forge-ci-tunnel
SSHD_CONF=/etc/ssh/sshd_config.d/00-forge-ci.conf
IMAGE=/var/lib/forge-ci-worker.img
UNITS=/etc/systemd/system
MOUNT='var-lib-forge\x2dci\x2dworker.mount'
UV_VERSION=0.14.0
UV_SHA256=5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9
DOCKER_KEY=9DC858229FC7DD38854AE2D88D81803C0EBFCD88
JOB=forge-ci-install.service
LOG=/var/log/forge-ci-install.log
HERE=$(cd "$(dirname "${BASH_SOURCE[0]:-.}")" 2>/dev/null && pwd || pwd)

say() { printf '\n==> %s\n' "$*"; }
die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}
clamp() {
  local v=$1
  ((v < $2)) && v=$2
  ((v > $3)) && v=$3
  echo "$v"
}

saved() {
  sed -n "s/^$1=\([0-9]\{1,9\}\).*/\1/p" "$2" 2>/dev/null | head -n 1 || true
}

facts() {
  . /etc/os-release
  OS="$ID $VERSION_ID"
  CODENAME=${VERSION_CODENAME:-}
  CPUS=$(nproc)
  RAM=$(awk '/^MemTotal:/{print int($2/1024)}' /proc/meminfo)
  AVAILABLE=$(awk '/^MemAvailable:/{print int($2/1024)}' /proc/meminfo)
  read -r DISK FREE < <(df -Pm /var/lib | awk 'NR==2{print $2, $4}')
  # The main server runs the API. An extra worker gets the API through a tunnel.
  HAS=none
  if [ -e "$UNITS/forge-ci-api.service" ]; then
    HAS=main
  elif [ -e "$UNITS/forge-ci-worker.service" ]; then
    HAS=worker
  fi
  INSTALLED=no
  [ ! -e "$IMAGE" ] || INSTALLED=yes
  # Match the worker, which leaves at least one core and 30% of RAM for the host.
  MAX_CPU=$((CPUS > 1 ? CPUS - 1 : 1))
  MAX_MEMORY=$((RAM * 70 / 100))
  if [ "$INSTALLED" = yes ]; then
    # Keep the limits in use, unless this server became too small for them.
    local cpu memory
    cpu=$(saved CPUQuota "$UNITS/forgeci.slice")
    memory=$(saved MemoryMax "$UNITS/forgeci.slice")
    cpu=$((${cpu:-0} / 100))
    if ((cpu >= 1 && cpu <= MAX_CPU)); then CPU=${CPU:-$cpu}; fi
    if ((${memory:-0} >= 900 && memory <= MAX_MEMORY)); then MEMORY=${MEMORY:-$memory}; fi
    RESERVE=${RESERVE:-$(saved FORGE_WORKER_DISK_RESERVE_MB "$ETC/worker.env")}
    # The runner disk keeps its first size.
    STORE_GB=$(($(stat -c %s "$IMAGE") / 1073741824))
  fi
  MEMORY=${MEMORY:-$(clamp $((RAM / 3)) 1024 12288)}
  CPU=${CPU:-$(clamp $((CPUS / 2)) 1 64)}
  STORE_GB=${STORE_GB:-$(clamp $((FREE / 5120)) 12 60)}
  RESERVE=${RESERVE:-$(clamp $((DISK / 10)) 5120 51200)}
}

problems() {
  case "$OS" in
    "ubuntu 22.04" | "ubuntu 24.04" | "debian 12") ;;
    *) echo "Unsupported system: $OS. Use Ubuntu 22.04, Ubuntu 24.04 or Debian 12." ;;
  esac
  case "$ROLE $HAS" in
    "worker main") echo "This server already runs Forge CI itself. Use another one, or remove it there first: forge uninstall" ;;
    "main worker") echo "This server is an extra worker. Remove it first: forge workers remove" ;;
  esac
  [ "$(uname -m)" = x86_64 ] || echo "Unsupported processor: $(uname -m). Use x86-64."
  [ "$(stat -fc %T /sys/fs/cgroup)" = cgroup2fs ] || echo "cgroup v2 is required."
  [ -d /run/systemd/system ] || echo "systemd is required."
  ((CPUS >= 2)) || echo "At least 2 CPU cores are required."
  ((RAM >= 1900)) || echo "At least 2 GiB of RAM is required."
  ((MEMORY >= 900 && MEMORY <= MAX_MEMORY)) || echo "The memory budget must be 900 to $MAX_MEMORY MiB."
  ((CPU >= 1 && CPU <= MAX_CPU)) || echo "The CPU budget must be 1 to $MAX_CPU cores."
  ((STORE_GB >= 12)) || echo "The runner disk must be at least 12 GiB."
  if [ "$INSTALLED" = no ]; then
    ((FREE - STORE_GB * 1024 >= RESERVE)) ||
      echo "Not enough disk: $((FREE / 1024)) GiB free, but $STORE_GB GiB for jobs plus $((RESERVE / 1024)) GiB spare are needed."
    # On a worker that has joined, the main server already listens there for it.
    if [ "$ROLE" = worker ] && [ -e "$TUNNEL/.ssh/authorized_keys" ]; then
      :
    elif command -v ss >/dev/null && ss -Hltn "sport = :$PORT" | grep -q .; then
      echo "Port $PORT is already in use."
    fi
    if dpkg-query -W -f '${Status}\n' docker.io containerd podman-docker 2>/dev/null | grep -q ' installed$'; then
      echo "Distribution Docker packages are installed. Replacing them could stop your containers."
    fi
  fi
}

check() {
  facts
  printf '%s=%s\n' os "$OS" cpus "$CPUS" ram_mb "$RAM" available_mb "$AVAILABLE" \
    disk_free_mb "$FREE" installed "$INSTALLED" role "$HAS" budget_memory_mb "$MEMORY" budget_cpus "$CPU" \
    budget_disk_gb "$STORE_GB" disk_reserve_mb "$RESERVE"
  problems | sed 's/^/problem=/'
}

have() { dpkg-query -W -f '${Status}' "$1" 2>/dev/null | grep -q 'ok installed'; }

packages() {
  say "Installing packages"
  local wanted=(ca-certificates curl gnupg uidmap dbus-user-session slirp4netns nftables
    docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-ce-rootless-extras)
  local missing=() p
  for p in "${wanted[@]}"; do have "$p" || missing+=("$p"); done
  if ((${#missing[@]} == 0)); then
    echo "All packages are present."
    return
  fi
  local safe=(-yq --no-upgrade --no-remove --no-install-recommends)
  if ! apt-cache show docker-ce-rootless-extras >/dev/null 2>&1; then
    if ! { have ca-certificates && have curl && have gnupg; }; then
      apt-get update -q
      apt-get install "${safe[@]}" ca-certificates curl gnupg
    fi
    install -d -m 755 /etc/apt/keyrings
    curl -fsSL "https://download.docker.com/linux/$ID/gpg" -o /etc/apt/keyrings/forge-docker.asc
    # A throwaway home, so gpg does not create one for root.
    GNUPGHOME=$(mktemp -d) gpg --show-keys --with-colons /etc/apt/keyrings/forge-docker.asc | grep -q "^fpr:*$DOCKER_KEY:" ||
      die "Docker's signing key does not match the expected fingerprint."
    echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/forge-docker.asc] https://download.docker.com/linux/$ID $CODENAME stable" \
      >/etc/apt/sources.list.d/forge-docker.list
  fi
  apt-get update -q
  # Only rootless Docker is used. Keep a root daemon from ever starting.
  if ! have docker-ce; then
    systemctl mask docker.service docker.socket containerd.service >/dev/null 2>&1
    install -d -m 755 "$ETC"
    touch "$ETC/masked-docker"
  fi
  # Rootless Docker must match an existing Docker. Otherwise apt upgrades that Docker,
  # which restarts it together with every container it runs.
  if have docker-ce; then
    local version
    version=$(dpkg-query -W -f '${Version}' docker-ce)
    for p in "${!missing[@]}"; do
      case ${missing[p]} in
        docker-ce-cli | docker-ce-rootless-extras) missing[p]+="=$version" ;;
      esac
    done
  fi
  local changes
  changes=$(apt-get install -s "${safe[@]}" "${missing[@]}") ||
    die "Packages that match your current Docker are not available. Update Docker yourself, then try again."
  # In a simulation, "Inst name [old version]" means an installed package changes.
  if grep -qE '^(Inst (docker-ce|containerd\.io) \[|Remv )' <<<"$changes"; then
    die "This would change your running Docker and restart its containers. Update Docker yourself, then try again."
  fi
  apt-get install "${safe[@]}" "${missing[@]}"
}

accounts() {
  say "Creating accounts"
  if [ "$ROLE" = main ]; then
    id "$API_USER" >/dev/null 2>&1 ||
      useradd --system --user-group --home-dir "$DATA" --shell /usr/sbin/nologin "$API_USER"
  fi
  id "$RUN_USER" >/dev/null 2>&1 ||
    useradd --system --user-group --home-dir "$STORE/home" --shell /usr/sbin/nologin "$RUN_USER"
  local file start
  for file in /etc/subuid /etc/subgid; do
    if ! grep -q "^$RUN_USER:" "$file"; then
      start=$(awk -F: 'BEGIN{m=231072}{e=$2+$3; if(e>m)m=e}END{print m}' "$file")
      echo "$RUN_USER:$start:65536" >>"$file"
    fi
  done
  RUN_UID=$(id -u "$RUN_USER")
  install -d -m 755 "$ETC" "$OPT"
  [ "$ROLE" = worker ] || install -d -m 700 -o "$API_USER" -g "$API_USER" "$DATA"
}

token() {
  install -d -m 755 "$ETC"
  if [ ! -e "$ETC/worker.token" ]; then
    (umask 077 && head -c 48 /dev/urandom | base64 -w0 | tr '+/' '-_' >"$ETC/worker.token")
  fi
  DIGEST=$(sha256sum <"$ETC/worker.token" | cut -d' ' -f1)
}

create_image() {
  # Reserve the space now so jobs can never surprise the host later.
  (umask 077 && fallocate -l "$2" "$1")
  # Without nodiscard, formatting gives the reserved space back to the host.
  mkfs.ext4 -q -F -m 0 -E nodiscard -L forge-ci "$1"
}

hold_space() {
  # Earlier versions lost the reservation. Filling the gaps keeps the contents.
  local size held free
  size=$(stat -c %s "$1")
  held=$(($(stat -c '%b * %B' "$1")))
  ((held < size)) || return 0
  free=$(df -PB1 "$1" | awk 'NR==2{print $4}')
  if ((free - (size - held) >= RESERVE * 1048576)); then
    fallocate -l "$size" "$1"
  else
    say "Not enough free disk to reserve all of the runner disk"
  fi
}

storage() {
  say "Preparing the runner disk"
  install -d -m 755 "$STORE"
  if [ ! -e "$IMAGE" ]; then
    create_image "$IMAGE.new" "${STORE_GB}G"
    mv "$IMAGE.new" "$IMAGE"
  fi
  hold_space "$IMAGE"
  cat >"$UNITS/$MOUNT" <<UNIT
[Unit]
Description=Forge CI runner disk
[Mount]
What=$IMAGE
Where=$STORE
Type=ext4
Options=loop,nodev,nosuid,noatime,commit=60
[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
  systemctl enable -q --now "$MOUNT"
  mountpoint -q "$STORE" || die "The runner disk did not mount."
  chown "$RUN_USER:$RUN_USER" "$STORE"
  chmod 711 "$STORE"
  install -d -m 700 -o "$RUN_USER" -g "$RUN_USER" "$STORE/home"
}

limits() {
  # No dash in the name: systemd would nest it in a parent slice with normal priority.
  say "Limiting CI to $CPU CPU, $MEMORY MiB RAM and no swap"
  cat >"$UNITS/forgeci.slice" <<UNIT
[Unit]
Description=Forge CI resource budget
[Slice]
CPUQuota=$((CPU * 100))%
CPUWeight=10
IOWeight=10
MemoryHigh=$((MEMORY * 95 / 100))M
MemoryMax=${MEMORY}M
MemorySwapMax=0
TasksMax=8192
UNIT
  install -d "$UNITS/user@$RUN_UID.service.d"
  cat >"$UNITS/user@$RUN_UID.service.d/forge-ci.conf" <<UNIT
[Unit]
RequiresMountsFor=$STORE
[Service]
Slice=forgeci.slice
Delegate=cpu cpuset io memory pids
UNIT
  # Rootless Docker drops every limit whose controller is missing from this slice, even
  # though its containers run elsewhere. systemd gives it the CPU controller only while
  # somebody is logged in, unless the slice asks for it. 100 is the normal weight.
  install -d "$UNITS/user-$RUN_UID.slice.d"
  cat >"$UNITS/user-$RUN_UID.slice.d/forge-ci.conf" <<UNIT
[Slice]
CPUWeight=100
MemoryAccounting=yes
TasksAccounting=yes
UNIT
}

firewall() {
  say "Blocking jobs from this server and private networks"
  local dns4="" dns6="" ns
  while read -r ns; do
    case "$ns" in *:*) dns6+="${dns6:+, }$ns" ;; *) dns4+="${dns4:+, }$ns" ;; esac
  done < <(awk '$1=="nameserver"{sub(/%.*/,"",$2); print $2}' /etc/resolv.conf | sort -u)
  {
    # Declaring before deleting makes the reload atomic and repeatable.
    echo "table inet forge_ci"
    echo "delete table inet forge_ci"
    echo "table inet forge_ci {"
    # A reset fails at once. Other rejections leave a job waiting for a timeout.
    echo "  chain refuse {"
    echo "    meta l4proto tcp reject with tcp reset"
    echo "    reject with icmpx type admin-prohibited"
    echo "  }"
    # Match only packets owned by the runner account. Packets of closed sockets have
    # no owner, so a rule for "everyone else" would cut off other services.
    echo "  chain output {"
    echo "    type filter hook output priority filter; policy accept;"
    echo "    meta skuid $RUN_UID jump jobs"
    echo "  }"
    echo "  chain jobs {"
    [ -z "$dns4" ] || echo "    ip daddr { $dns4 } meta l4proto { tcp, udp } th dport 53 accept"
    [ -z "$dns6" ] || echo "    ip6 daddr { $dns6 } meta l4proto { tcp, udp } th dport 53 accept"
    echo "    ip daddr 127.0.0.1 tcp dport $PORT accept"
    # Traffic to any of the host's own addresses also leaves through lo.
    echo "    oifname lo jump refuse"
    echo "    ip daddr { 0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 127.0.0.0/8, 169.254.0.0/16, 172.16.0.0/12, 192.0.0.0/24, 192.168.0.0/16, 198.18.0.0/15, 224.0.0.0/3 } jump refuse"
    echo "    ip6 daddr { ::1, ::ffff:0:0/96, 64:ff9b::/96, fc00::/7, fe80::/10, ff00::/8 } jump refuse"
    echo "  }"
    echo "}"
  } >"$ETC/firewall.nft"
  nft -c -f "$ETC/firewall.nft"
  cat >"$UNITS/forge-ci-firewall.service" <<UNIT
[Unit]
Description=Forge CI job network rules
After=nftables.service ufw.service
PartOf=nftables.service
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f $ETC/firewall.nft
ExecReload=/usr/sbin/nft -f $ETC/firewall.nft
ExecStop=-/usr/sbin/nft delete table inet forge_ci
[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
  systemctl enable -q forge-ci-firewall.service
  systemctl restart forge-ci-firewall.service
}

as_runner() {
  (cd / && runuser -u "$RUN_USER" -- env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME="$STORE/home" \
    XDG_RUNTIME_DIR="/run/user/$RUN_UID" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$RUN_UID/bus" \
    DOCKER_HOST="unix:///run/user/$RUN_UID/docker.sock" "$@")
}

rootless() {
  say "Starting rootless Docker"
  local units=$STORE/home/.config/systemd/user
  # runc asks busctl who owns the session. systemd answers from the slice name, which
  # is ours instead of user-$RUN_UID.slice, so runc would turn to the host's systemd.
  install -d -m 755 "$OPT/shim"
  printf '#!/bin/sh\necho OwnerUID=%s\n' "$RUN_UID" >"$OPT/shim/busctl"
  chmod 755 "$OPT/shim/busctl"
  # Written by the runner account itself, so a link planted there gains nothing.
  as_runner mkdir -p "$STORE/docker" "$STORE/home/.config/docker" "$units/default.target.wants"
  local daemon_json="$STORE/home/.config/docker/daemon.json"
  local unit_file="$units/docker.service"
  local old_daemon="" old_unit="" new_daemon new_unit
  old_daemon=$(as_runner cat "$daemon_json" 2>/dev/null || true)
  old_unit=$(as_runner cat "$unit_file" 2>/dev/null || true)
  new_daemon=$(printf '{"data-root": "%s/docker", "exec-opts": ["native.cgroupdriver=systemd"], "log-driver": "none"}\n' "$STORE")
  new_unit=$(cat <<UNIT
[Unit]
Description=Rootless Docker for Forge CI
[Service]
Environment=PATH=$OPT/shim:/usr/bin:/sbin:/usr/sbin:/bin
ExecStart=/usr/bin/dockerd-rootless.sh
ExecReload=/bin/kill -s HUP \$MAINPID
Type=notify
NotifyAccess=all
Restart=always
RestartSec=5
TimeoutStartSec=300
LimitNOFILE=infinity
LimitNPROC=infinity
LimitCORE=0
TasksMax=infinity
Delegate=yes
KillMode=mixed
UNIT
)
  printf '%s\n' "$new_daemon" | as_runner tee "$daemon_json" >/dev/null
  printf '%s\n' "$new_unit" | as_runner tee "$unit_file" >/dev/null
  as_runner ln -sfn ../docker.service "$units/default.target.wants/docker.service"
  systemctl daemon-reload
  loginctl enable-linger "$RUN_USER"
  systemctl start "user@$RUN_UID.service"
  as_runner systemctl --user daemon-reload
  # Only restart Docker when it is not yet running or its configuration changed.
  if ! as_runner systemctl --user is-active --quiet docker.service ||
    [ "$old_daemon" != "$new_daemon" ] || [ "$old_unit" != "$new_unit" ]; then
    systemctl stop forge-ci-worker.service 2>/dev/null || true
    as_runner systemctl --user restart docker.service
  fi
  as_runner docker info --format 'Docker {{.ServerVersion}}, storage {{.Driver}}, cgroups by {{.CgroupDriver}}, data in {{.DockerRootDir}}'
}

application() {
  say "Installing Forge CI"
  install -d "$OPT/bin" "$OPT/image"
  if [ "$("$OPT/bin/uv" --version 2>/dev/null | cut -d' ' -f2)" != "$UV_VERSION" ]; then
    local tmp
    tmp=$(mktemp -d)
    curl -fsSL -o "$tmp/uv.tgz" \
      "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-x86_64-unknown-linux-gnu.tar.gz"
    echo "$UV_SHA256  $tmp/uv.tgz" | sha256sum -c --quiet || die "The uv download is corrupt."
    tar -xzf "$tmp/uv.tgz" -C "$tmp" --strip-components=1
    install -m 755 "$tmp/uv" "$OPT/bin/uv"
    rm -r -- "${tmp:?}"
  fi
  export UV_PYTHON_INSTALL_DIR=$OPT/python UV_NO_CACHE=1 UV_NO_CONFIG=1
  # Virtual environments are not movable. Stop the worker first while the API is still
  # reachable so any running job stops cleanly and closes its lease before the API stops.
  systemctl stop forge-ci-worker.service 2>/dev/null || true
  systemctl stop forge-ci-api.service 2>/dev/null || true
  "$OPT/bin/uv" venv -q --clear --managed-python --python 3.12 "$OPT/venv"
  "$OPT/bin/uv" pip install -q --python "$OPT/venv/bin/python" --require-hashes -r "$HERE/requirements.txt"
  "$OPT/bin/uv" pip install -q --python "$OPT/venv/bin/python" --no-deps "$HERE"/forge_ci-*.whl
  install -m 644 "$HERE/Dockerfile" "$OPT/image/Dockerfile"
  install -m 755 "$HERE/install.sh" "$OPT/install.sh"

  token
  chown "$RUN_USER:$RUN_USER" "$ETC/worker.token"
  chmod 400 "$ETC/worker.token"
  [ "$ROLE" = worker ] || api_service
  worker_service
  systemctl daemon-reload
}

api_service() {
  cat >"$ETC/api.env" <<ENV
FORGE_CI_ENVIRONMENT=production
FORGE_CI_HOST=127.0.0.1
FORGE_CI_PORT=$PORT
FORGE_CI_DATABASE_PATH=$DATA/forge-ci.db
FORGE_CI_ACTIONS='{"workers":[{"id":"vps","token_digest":"$DIGEST"}]}'
ENV
  cat >"$UNITS/forge-ci-api.service" <<UNIT
[Unit]
Description=Forge CI API and dashboard
After=network-online.target
Wants=network-online.target
[Service]
User=$API_USER
Group=$API_USER
Slice=forgeci.slice
# Stay responsive while a job uses the rest of the CI budget.
CPUWeight=1000
WorkingDirectory=$DATA
EnvironmentFile=$ETC/api.env
EnvironmentFile=-$ETC/github.env
EnvironmentFile=-$ETC/host.env
ExecStartPre=$OPT/venv/bin/python -m forge_ci.migrations upgrade head
ExecStart=$OPT/venv/bin/python -m forge_ci
# Migrations on a small, busy VPS can take longer than the default 90 seconds.
TimeoutStartSec=600
Restart=on-failure
RestartSec=5
UMask=0077
NoNewPrivileges=yes
CapabilityBoundingSet=
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths=$DATA
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
RestrictNamespaces=yes
LockPersonality=yes
SystemCallFilter=@system-service
[Install]
WantedBy=multi-user.target
UNIT
  # One per extra worker. It offers this API on the worker's own loopback address.
  cat >"$UNITS/forge-ci-tunnel@.service" <<UNIT
[Unit]
Description=Forge CI connection to worker %i
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=0
[Service]
# ssh goes to the background only after the worker accepted the connection.
Type=forking
User=$TUNNEL_USER
Group=$TUNNEL_USER
Slice=forgeci.slice
CPUWeight=1000
# After a network failure the worker can still hold the old connection and its port.
# Any session closes them, including itself, so this always reports a failure.
ExecStartPre=-/usr/bin/ssh -F $ETC/tunnels/%i.conf -T forge-worker
ExecStart=/usr/bin/ssh -F $ETC/tunnels/%i.conf -f -N -R 127.0.0.1:$PORT:127.0.0.1:$PORT forge-worker
TimeoutStartSec=60
Restart=always
RestartSec=5
UMask=0077
NoNewPrivileges=yes
CapabilityBoundingSet=
ProtectSystem=strict
ProtectHome=yes
InaccessiblePaths=$DATA
PrivateTmp=yes
PrivateDevices=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
[Install]
WantedBy=multi-user.target
UNIT
}

worker_service() {
  cat >"$ETC/worker.env" <<ENV
FORGE_API_URL=http://127.0.0.1:$PORT
FORGE_WORKER_TOKEN_FILE=$ETC/worker.token
FORGE_WORKER_DISK_RESERVE_MB=$RESERVE
ENV
  cat >"$UNITS/forge-ci-worker.service" <<UNIT
[Unit]
Description=Forge CI worker
After=forge-ci-api.service forge-ci-firewall.service user@$RUN_UID.service
Requires=forge-ci-firewall.service user@$RUN_UID.service
RequiresMountsFor=$STORE
[Service]
# The worker reports ready after its safety checks and first contact with the API.
Type=notify
TimeoutStartSec=180
TimeoutStopSec=45
User=$RUN_USER
Group=$RUN_USER
Slice=forgeci.slice
# Stay responsive while a job uses the rest of the CI budget.
CPUWeight=1000
WorkingDirectory=$STORE
Environment=XDG_RUNTIME_DIR=/run/user/$RUN_UID
EnvironmentFile=$ETC/worker.env
ExecStart=$OPT/venv/bin/python -m forge_worker
Restart=always
RestartSec=10
UMask=0077
NoNewPrivileges=yes
CapabilityBoundingSet=
ProtectSystem=strict
# ProtectHome= would also hide /run/user, where rootless Docker listens.
InaccessiblePaths=-/home -/root -$DATA
ReadWritePaths=$STORE
ProtectKernelModules=yes
[Install]
WantedBy=multi-user.target
UNIT
  cat >"$UNITS/forge-ci-image.service" <<UNIT
[Unit]
Description=Refresh the Forge CI runner image
[Service]
Type=oneshot
ExecStart=$OPT/install.sh image
UNIT
  cat >"$UNITS/forge-ci-image.timer" <<UNIT
[Unit]
Description=Refresh the Forge CI runner image weekly
[Timer]
OnCalendar=Sun 04:00
RandomizedDelaySec=2h
Persistent=yes
[Install]
WantedBy=timers.target
UNIT
}

image() {
  RUN_UID=$(id -u "$RUN_USER")
  say "Building the runner image (the first time takes several minutes)"
  # GitHub stops accepting runners that fall too far behind.
  # A stuck build must not block setup, or the weekly refresh, for ever.
  as_runner timeout --kill-after=30 3600 docker build -q --pull -t forge-runner:local - \
    <"$OPT/image/Dockerfile" || die "The runner image could not be built. Run forge connect again."
  as_runner docker image prune -f >/dev/null
  # Building does not prove that a limited container can start.
  as_runner docker run --rm --network=none --memory=64m --cpus=0.5 --entrypoint=/bin/true \
    forge-runner:local || die "Rootless Docker cannot start a container with limits."
}

start() {
  say "Starting Forge CI"
  systemctl enable -q forge-ci-worker.service forge-ci-image.timer
  if [ "$ROLE" = main ]; then
    systemctl enable -q forge-ci-api.service
    systemctl start forge-ci-api.service
  fi
  local ready=no _
  for _ in $(seq 60); do
    if curl -fsS "http://127.0.0.1:$PORT/health/ready" >/dev/null 2>&1; then
      ready=yes
      break
    fi
    sleep 1
  done
  if [ "$ready" = no ]; then
    [ "$ROLE" = main ] || die "The main server is not connected. Run the same command again."
    die "The API did not become ready. See: journalctl -u forge-ci-api"
  fi
  systemctl start forge-ci-image.timer
  systemctl start forge-ci-worker.service ||
    die "The worker did not start. See: journalctl -u forge-ci-worker"
  local state
  state=$(systemctl show -P StatusText forge-ci-worker.service)
  case $state in
    Stopped*) die "The worker cannot run jobs. $state" ;;
  esac
  echo "Forge CI is running. Worker: $state"
}

# Use the API account so SQLite never gets files that only root can open.
as_api() {
  (cd "$DATA" && runuser -u "$API_USER" -- env FORGE_CI_DATABASE_PATH="$DATA/forge-ci.db" \
    "$OPT/venv/bin/python" -m forge_ci.admin "$@")
}

named() { [[ ${1:-} =~ ^[a-z0-9][a-z0-9-]{0,31}$ ]] || die "Use lowercase letters, digits and dashes for the name."; }

# The main server connects to its workers, so it never accepts a new login itself.
tunnel_key() {
  id "$TUNNEL_USER" >/dev/null 2>&1 ||
    useradd --system --user-group --home-dir "$TUNNEL" --shell /usr/sbin/nologin "$TUNNEL_USER"
  install -d -m 755 "$ETC/tunnels"
  [ -e "$ETC/tunnel.key" ] || ssh-keygen -q -t ed25519 -N "" -C "" -f "$ETC/tunnel.key"
  chown "$TUNNEL_USER:$TUNNEL_USER" "$ETC/tunnel.key"
  chmod 400 "$ETC/tunnel.key"
  cat "$ETC/tunnel.key.pub"
}

# Reads: digest, address and port on one line each, then the worker's SSH host keys.
worker_add() {
  local name=$1 digest host port line hosts="" conf=$ETC/tunnels/$1.conf work problem
  read -r digest && read -r host && read -r port || die "incomplete request"
  [[ $digest =~ ^[a-f0-9]{64}$ ]] || die "invalid digest"
  [[ $host =~ ^[A-Za-z0-9:][A-Za-z0-9.:_-]{0,252}$ ]] || die "invalid address"
  [[ $port =~ ^[0-9]{1,5}$ ]] || die "invalid port"
  while read -r line; do
    [[ $line =~ ^[a-z0-9-]+\ [A-Za-z0-9+/=]+$ ]] || die "invalid host key"
    hosts+="forge-worker $line"$'\n'
  done
  [ -n "$hosts" ] || die "The new server has no SSH host key."
  tunnel_key >/dev/null
  printf '%s' "$hosts" >"$conf.hosts.new"
  cat >"$conf.new" <<CONF
Host forge-worker
  HostName $host
  Port $port
  User $TUNNEL_USER
  HostKeyAlias forge-worker
  UserKnownHostsFile $conf.hosts.new
  GlobalKnownHostsFile /dev/null
  StrictHostKeyChecking yes
  UpdateHostKeys no
  IdentityFile $ETC/tunnel.key
  IdentitiesOnly yes
  BatchMode yes
  ConnectTimeout 15
  ExitOnForwardFailure yes
  ServerAliveInterval 10
  ServerAliveCountMax 3
CONF
  systemctl stop "forge-ci-tunnel@$name.service" 2>/dev/null || true
  # Try it before anything is saved. Keep the path short, because sockets need that.
  work=$(mktemp -d /tmp/forge-XXXXXX)
  chown "$TUNNEL_USER" "$work"
  local try=(runuser -u "$TUNNEL_USER" -- timeout 40 ssh -F "$conf.new")
  "${try[@]}" -T forge-worker </dev/null >/dev/null 2>&1 || true
  if "${try[@]}" -M -S "$work/s" -f -N -R "127.0.0.1:$PORT:127.0.0.1:$PORT" forge-worker \
    </dev/null >/dev/null 2>"$conf.log"; then
    "${try[@]}" -S "$work/s" -O exit forge-worker 2>/dev/null || true
    problem=""
  else
    problem=$(tail -n 1 "$conf.log")
    # A server that never answers leaves no message.
    problem=${problem:-It did not answer.}
  fi
  rm -rf -- "${work:?}"
  rm -f -- "$conf.log"
  if [ -n "$problem" ] ||
    ! printf '{"id":"%s","token_digest":"%s"}' "$name" "$digest" | as_api worker-add; then
    rm -f -- "$conf.new" "$conf.hosts.new"
    # An existing worker goes back to the connection that worked before.
    [ ! -e "$conf" ] || systemctl start "forge-ci-tunnel@$name.service" || true
    case $problem in
      "") exit 1 ;;
      *"Permission denied"*) die "The new server refused $TUNNEL_USER. If its SSH settings use AllowUsers or AllowGroups, add $TUNNEL_USER there." ;;
      *"forwarding failed"*) die "The new server does not allow the connection. Its SSH settings need AllowTcpForwarding yes, and port $PORT must be free." ;;
      *"Host key verification failed"*) die "$host is a different server when the main server connects to it. Use --address with one that both can reach." ;;
      *) die "The main server could not reach $host on port $port. ${problem%.}. Use --address if it needs another address." ;;
    esac
  fi
  mv -f "$conf.hosts.new" "$conf.hosts"
  sed -i "s#$conf.hosts.new#$conf.hosts#" "$conf.new"
  mv -f "$conf.new" "$conf"
  systemctl enable -q "forge-ci-tunnel@$name.service"
  systemctl start "forge-ci-tunnel@$name.service" || die "The connection to $name did not start."
}

worker_remove() {
  local conf=$ETC/tunnels/$1.conf
  systemctl disable -q --now "forge-ci-tunnel@$1.service" 2>/dev/null || true
  systemctl reset-failed "forge-ci-tunnel@$1.service" 2>/dev/null || true
  rm -f -- "$conf" "$conf.hosts"
  as_api worker-remove "$1"
}

# The key alone cannot express these. Without them, GatewayPorts yes would offer the API on
# every address, and the account could create sockets in shared folders.
tunnel_limits() {
  local found
  cat >"$SSHD_CONF" <<CONF
# Written by Forge CI. Only for the connection from the main server.
Match User $TUNNEL_USER
  GatewayPorts no
  AllowTcpForwarding remote
  AllowStreamLocalForwarding no
Match all
CONF
  chmod 644 "$SSHD_CONF"
  # Ask sshd itself, because other settings or a missing Include can win.
  found=$(sshd -T -C "user=$TUNNEL_USER,host=main,addr=127.0.0.1" 2>/dev/null) || found=""
  if ! grep -qix "gatewayports no" <<<"$found" ||
    ! grep -qix "allowstreamlocalforwarding no" <<<"$found"; then
    rm -f -- "$SSHD_CONF"
    die "This server's SSH settings do not accept limits for $TUNNEL_USER. Check them with: sudo sshd -t. /etc/ssh/sshd_config must include /etc/ssh/sshd_config.d/*.conf."
  fi
  # Open connections stay. Without a running service, each connection reads the settings anyway.
  ! systemctl -q is-active ssh.service || systemctl reload ssh.service
}

# On an extra worker. Reads the main server's public key. The account can do one thing:
# let the main server listen on this server's loopback address.
join() {
  root
  local key file=$TUNNEL/.ssh/authorized_keys host
  read -r key || true
  [[ $key =~ ^ssh-ed25519\ [A-Za-z0-9+/]{68}$ ]] || die "invalid key"
  # Its shell runs only the fixed command below. "*" means that no password works.
  id "$TUNNEL_USER" >/dev/null 2>&1 ||
    useradd --system --user-group --home-dir "$TUNNEL" --shell /bin/sh --password '*' "$TUNNEL_USER"
  tunnel_limits
  # Owned by root, so the account cannot change what its key may do.
  install -d -m 755 "$TUNNEL" "$TUNNEL/.ssh"
  # Port 1 stands for "none", which this file has no word for.
  printf 'restrict,port-forwarding,permitlisten="127.0.0.1:%s",permitopen="127.0.0.1:1",command="/usr/bin/pkill -u %s sshd" %s\n' \
    "$PORT" "$TUNNEL_USER" "$key" >"$file.new"
  chmod 644 "$file.new"
  mv -f "$file.new" "$file"
  token
  echo "$DIGEST"
  for host in /etc/ssh/ssh_host_*_key.pub; do
    [ ! -r "$host" ] || cut -d' ' -f1,2 "$host"
  done
}

admin() {
  root
  local python=$OPT/venv/bin/python
  case ${1:-} in
    login-link | workers) as_api "$1" ;;
    tunnel-key) tunnel_key ;;
    worker-add) named "${2:-}" && worker_add "$2" ;;
    worker-remove) named "${2:-}" && worker_remove "$2" ;;
    accounts | installations)
      (cd "$ETC" && "$python" -m forge_ci.admin "$1")
      ;;
    github | add-github | approve | repositories | public-url)
      (cd "$ETC" && flock .github.lock "$python" -m forge_ci.admin "$@")
      systemctl restart forge-ci-api.service
      ;;
    status)
      local unit
      for unit in api worker firewall; do
        printf '%-10s %s  %s\n' "$unit" "$(systemctl show -P ActiveState "forge-ci-$unit")" \
          "$(systemctl show -P StatusText "forge-ci-$unit")"
      done
      for unit in "$ETC"/tunnels/*.conf; do
        [ -e "$unit" ] || continue
        unit=$(basename "$unit" .conf)
        printf '%-10s %s  %s\n' "$unit" "$(systemctl show -P ActiveState "forge-ci-tunnel@$unit")" "Connection to extra worker"
      done
      printf '\nRecent log\n'
      journalctl -q -u forge-ci-worker -u forge-ci-api -n 15 --no-pager -o short-iso
      ;;
    *) die "unknown admin command" ;;
  esac
}

# Run the installer as its own service. A dropped connection then cannot stop it
# halfway, and connecting again shows the same installation.
detach() {
  root
  local lines=+1
  if [ "$(systemctl show -P SubState "$JOB")" = running ]; then
    echo "An installation is already running. Showing its progress."
    lines=20
  elif [ "${1:-}" = --attach ]; then
    [ "$(systemctl show -P LoadState "$JOB")" != not-found ] ||
      die "The VPS restarted during installation. Run forge connect again."
    lines=5
  else
    systemctl stop "$JOB" 2>/dev/null || true
    systemctl reset-failed "$JOB" 2>/dev/null || true
    : >"$LOG"
    # RemainAfterExit keeps the result readable for a later connection.
    systemd-run -q --unit="$JOB" -p RemainAfterExit=yes -p StandardOutput="append:$LOG" \
      -p StandardError="append:$LOG" /bin/bash "$HERE/install.sh" install "$@"
  fi
  tail -n "$lines" -f "$LOG" &
  local viewer=$!
  while [ "$(systemctl show -P SubState "$JOB")" = running ]; do sleep 1; done
  sleep 1
  kill "$viewer" 2>/dev/null || true
  [ "$(systemctl show -P Result "$JOB")" = success ] ||
    die "Installation stopped. The full log is in $LOG on the VPS."
}

root() { [ "$(id -u)" = 0 ] || die "Run this step with sudo."; }

uninstall() {
  root
  local uid file
  if [ "$ROLE" = worker ] && [ -e "$UNITS/forge-ci-api.service" ]; then
    die "This server is not an extra worker any more. Nothing was removed from it."
  fi
  # Without this server they would keep running and wait for it.
  for file in /etc/forge-ci/tunnels/*.conf; do
    [ ! -e "$file" ] || die "Remove the extra workers first: forge workers remove $(basename "$file" .conf)"
  done
  say "Removing Forge CI"
  systemctl disable -q --now forge-ci-image.timer forge-ci-worker.service forge-ci-api.service 2>/dev/null || true
  if uid=$(id -u forge-runner 2>/dev/null); then
    loginctl disable-linger forge-runner 2>/dev/null || true
    systemctl stop "user@$uid.service" 2>/dev/null || true
    rm -f -- "/etc/systemd/system/user@${uid:?}.service.d/forge-ci.conf"
    rm -f -- "/etc/systemd/system/user-${uid:?}.slice.d/forge-ci.conf"
    rmdir -- "/etc/systemd/system/user@${uid:?}.service.d" \
      "/etc/systemd/system/user-${uid:?}.slice.d" 2>/dev/null || true
  fi
  systemctl disable -q --now forge-ci-firewall.service "$MOUNT" 2>/dev/null || true
  ! mountpoint -q /var/lib/forge-ci-worker || die "The runner disk is still in use. Nothing was deleted from it."
  rm -f -- '/etc/systemd/system/var-lib-forge\x2dci\x2dworker.mount' \
    /etc/systemd/system/forge-ci-api.service \
    /etc/systemd/system/forge-ci-worker.service \
    '/etc/systemd/system/forge-ci-tunnel@.service' \
    /etc/systemd/system/forge-ci-firewall.service \
    /etc/systemd/system/forge-ci-image.service \
    /etc/systemd/system/forge-ci-image.timer \
    /etc/systemd/system/forgeci.slice \
    /var/lib/systemd/timers/stamp-forge-ci-image.timer \
    /var/lib/forge-ci-worker.img
  rmdir /var/lib/forge-ci-worker 2>/dev/null || true
  rm -rf -- /opt/forge-ci /var/lib/forge-ci-tunnel /etc/forge-ci/tunnels
  rm -f -- /etc/forge-ci/tunnel.key /etc/forge-ci/tunnel.key.pub
  userdel forge-runner 2>/dev/null || true
  pkill -u forge-tunnel 2>/dev/null || true
  userdel --force forge-tunnel 2>/dev/null || true
  if [ -e "$SSHD_CONF" ]; then
    rm -f -- "$SSHD_CONF"
    systemctl reload ssh.service 2>/dev/null || true
  fi
  systemctl daemon-reload
  [ ! -e /etc/forge-ci/masked-docker ] ||
    printf '%s\n' "Docker packages stay installed, and their root service stays off. To use it:" \
      "  systemctl unmask docker.service docker.socket containerd.service"
  if [ "${PURGE:-no}" = yes ]; then
    rm -rf -- /var/lib/forge-ci /etc/forge-ci
    userdel forge-ci 2>/dev/null || true
    rm -f -- /var/log/forge-ci-install.log
    echo "Removed all history and credentials."
  else
    echo "Kept history and credentials. Use --purge to delete them."
  fi
}

ROLE=main
action=${1:-check}
shift || true
if [ "$action" = admin ]; then
  admin "$@"
  exit
elif [ "$action" = detach ]; then
  detach "$@"
  exit
fi
while (($#)); do
  case $1 in
    --memory-mb=*) MEMORY=${1#*=} ;;
    --cpus=*) CPU=${1#*=} ;;
    --disk-gb=*) STORE_GB=${1#*=} ;;
    --reserve-mb=*) RESERVE=${1#*=} ;;
    --role=worker) ROLE=worker ;;
    --purge) PURGE=yes ;;
    *) die "unknown option: $1" ;;
  esac
  shift
done
for value in "${MEMORY:-1}" "${CPU:-1}" "${STORE_GB:-1}" "${RESERVE:-1}"; do
  [[ $value =~ ^[0-9]{1,7}$ ]] || die "sizes must be whole numbers"
done

case $action in
  check) check ;;
  install)
    root
    facts
    found=$(problems)
    [ -z "$found" ] || die "$found"
    packages
    accounts
    storage
    limits
    firewall
    rootless
    application
    image
    start
    ;;
  join) join ;;
  image) root && image ;;
  uninstall) uninstall ;;
  *) die "unknown action: $action" ;;
esac
