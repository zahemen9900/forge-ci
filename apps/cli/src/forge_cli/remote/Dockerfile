# GitHub's own runner plus the build tools that hosted runners usually provide.
FROM ghcr.io/actions/actions-runner:latest
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      build-essential ca-certificates curl file git gnupg jq pkg-config python3 python3-pip \
      python3-venv rsync unzip wget xz-utils zip zstd \
 && apt-get clean
USER runner
