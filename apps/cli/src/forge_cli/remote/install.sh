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
PORT=8420
OPT=/opt/forge-ci
ETC=/etc/forge-ci
DATA=/var/lib/forge-ci
STORE=/var/lib/forge-ci-worker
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
    if command -v ss >/dev/null && ss -Hltn "sport = :$PORT" | grep -q .; then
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
    disk_free_mb "$FREE" installed "$INSTALLED" budget_memory_mb "$MEMORY" budget_cpus "$CPU" \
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
  id "$API_USER" >/dev/null 2>&1 ||
    useradd --system --user-group --home-dir "$DATA" --shell /usr/sbin/nologin "$API_USER"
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
  install -d -m 700 -o "$API_USER" -g "$API_USER" "$DATA"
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
  as_runner tee "$STORE/home/.config/docker/daemon.json" >/dev/null <<JSON
{"data-root": "$STORE/docker", "exec-opts": ["native.cgroupdriver=systemd"], "log-driver": "none"}
JSON
  as_runner tee "$units/docker.service" >/dev/null <<UNIT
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
  as_runner ln -sfn ../docker.service "$units/default.target.wants/docker.service"
  systemctl daemon-reload
  loginctl enable-linger "$RUN_USER"
  systemctl start "user@$RUN_UID.service"
  as_runner systemctl --user daemon-reload
  # Restart to apply changes from a newer version.
  systemctl stop forge-ci-worker.service 2>/dev/null || true
  as_runner systemctl --user restart docker.service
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
  # Virtual environments are not movable. Stop the services and rebuild in place.
  systemctl stop forge-ci-worker.service forge-ci-api.service 2>/dev/null || true
  "$OPT/bin/uv" venv -q --clear --managed-python --python 3.12 "$OPT/venv"
  "$OPT/bin/uv" pip install -q --python "$OPT/venv/bin/python" --require-hashes -r "$HERE/requirements.txt"
  "$OPT/bin/uv" pip install -q --python "$OPT/venv/bin/python" --no-deps "$HERE"/forge_ci-*.whl
  install -m 644 "$HERE/Dockerfile" "$OPT/image/Dockerfile"
  install -m 755 "$HERE/install.sh" "$OPT/install.sh"

  if [ ! -e "$ETC/worker.token" ]; then
    (umask 077 && head -c 48 /dev/urandom | base64 -w0 | tr '+/' '-_' >"$ETC/worker.token")
  fi
  chown "$RUN_USER:$RUN_USER" "$ETC/worker.token"
  chmod 400 "$ETC/worker.token"
  local digest
  digest=$(sha256sum <"$ETC/worker.token" | cut -d' ' -f1)
  cat >"$ETC/api.env" <<ENV
FORGE_CI_ENVIRONMENT=production
FORGE_CI_HOST=127.0.0.1
FORGE_CI_PORT=$PORT
FORGE_CI_DATABASE_PATH=$DATA/forge-ci.db
FORGE_CI_ACTIONS='{"workers":[{"id":"vps","token_digest":"$digest"}]}'
ENV
  cat >"$ETC/worker.env" <<ENV
FORGE_API_URL=http://127.0.0.1:$PORT
FORGE_WORKER_TOKEN_FILE=$ETC/worker.token
FORGE_WORKER_DISK_RESERVE_MB=$RESERVE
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
InaccessiblePaths=-/home -/root $DATA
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
  systemctl daemon-reload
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
  systemctl enable -q forge-ci-api.service forge-ci-worker.service forge-ci-image.timer
  systemctl start forge-ci-api.service
  local ready=no _
  for _ in $(seq 60); do
    if curl -fsS "http://127.0.0.1:$PORT/health/ready" >/dev/null 2>&1; then
      ready=yes
      break
    fi
    sleep 1
  done
  [ "$ready" = yes ] || die "The API did not become ready. See: journalctl -u forge-ci-api"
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

admin() {
  root
  local python=$OPT/venv/bin/python
  case ${1:-} in
    login-link)
      # Use the API account so SQLite never gets files that only root can open.
      (cd "$DATA" && runuser -u "$API_USER" -- env FORGE_CI_DATABASE_PATH="$DATA/forge-ci.db" \
        "$python" -m forge_ci.admin login-link)
      ;;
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
  say "Removing Forge CI"
  local uid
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
    /etc/systemd/system/forge-ci-firewall.service \
    /etc/systemd/system/forge-ci-image.service \
    /etc/systemd/system/forge-ci-image.timer \
    /etc/systemd/system/forgeci.slice \
    /var/lib/systemd/timers/stamp-forge-ci-image.timer \
    /var/lib/forge-ci-worker.img
  rmdir /var/lib/forge-ci-worker 2>/dev/null || true
  rm -rf -- /opt/forge-ci
  userdel forge-runner 2>/dev/null || true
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
  image) root && image ;;
  uninstall) uninstall ;;
  *) die "unknown action: $action" ;;
esac
