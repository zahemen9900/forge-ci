# GitHub's own runner plus the build tools that hosted runners usually provide.
FROM ghcr.io/actions/actions-runner:latest
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      build-essential ca-certificates curl ffmpeg file git gnupg jq pkg-config python3 python3-pip \
      python3-venv rsync unzip wget xz-utils zip zstd \
 && install -m 0755 -d /etc/apt/keyrings \
 && curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
      -o /etc/apt/keyrings/githubcli-archive-keyring.gpg \
 && chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg \
 && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
      > /etc/apt/sources.list.d/github-cli.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends gh \
 && apt-get clean \
 && rm -rf /var/lib/apt/lists/*
# Pre-install Node 22 LTS and Node 24 LTS into the image's own tool cache (never shared
# across jobs) so actions/setup-node resolves locally without downloading on every run.
ENV RUNNER_TOOL_CACHE=/opt/hostedtoolcache
RUN set -eu \
 && mkdir -p /opt/hostedtoolcache/node \
 && for major in 22 24; do \
      base="https://nodejs.org/dist/latest-v${major}.x"; \
      sums=$(mktemp); \
      curl -fsSL "$base/SHASUMS256.txt" -o "$sums"; \
      file=$(awk '/linux-x64\.tar\.xz$/{print $2; exit}' "$sums"); \
      ver=${file#node-v}; ver=${ver%-linux-x64.tar.xz}; \
      archive=$(mktemp); \
      curl -fsSL "$base/$file" -o "$archive"; \
      expected=$(awk -v f="$file" '$2==f{print $1; exit}' "$sums"); \
      echo "$expected  $archive" | sha256sum -c --quiet; \
      dest="/opt/hostedtoolcache/node/${ver}/x64"; \
      mkdir -p "$dest"; \
      tar -xJf "$archive" -C "$dest" --strip-components=1; \
      if [ ! -x "$dest/bin/corepack" ]; then \
        "$dest/bin/npm" install -g --no-audit --no-fund corepack; \
      fi; \
      touch "/opt/hostedtoolcache/node/${ver}/x64.complete"; \
      rm -f "$sums" "$archive"; \
    done \
 && chown -R runner:runner /opt/hostedtoolcache
# Pre-install uv with SHA-256 verification so Python workflows start immediately.
ARG UV_VERSION=0.14.0
ARG UV_SHA256=5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9
RUN set -eu \
 && tmp=$(mktemp -d) \
 && curl -fsSL -o "$tmp/uv.tgz" \
      "https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/uv-x86_64-unknown-linux-gnu.tar.gz" \
 && echo "${UV_SHA256}  $tmp/uv.tgz" | sha256sum -c --quiet \
 && tar -xzf "$tmp/uv.tgz" -C "$tmp" --strip-components=1 \
 && install -m 755 "$tmp/uv" "$tmp/uvx" /usr/local/bin/ \
 && rm -rf "$tmp"
# The base image lets everyone write here, so careful tools refuse to use it.
RUN chmod 755 /home/runner
USER runner
# GitHub has the job's log. Keep the runner's own debug output out of the VPS journal.
ENV ACTIONS_RUNNER_PRINT_LOG_TO_STDOUT=0
# Caches are mounted here. Docker would otherwise create the parents owned by root.
RUN mkdir -p ~/.cargo/registry ~/.cargo/git ~/.gradle/caches ~/.gradle/wrapper \
      ~/.m2/repository ~/.m2/wrapper
