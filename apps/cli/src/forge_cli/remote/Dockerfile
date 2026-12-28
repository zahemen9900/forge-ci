# GitHub's own runner plus the build tools that hosted runners usually provide.
FROM ghcr.io/actions/actions-runner:latest
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      build-essential ca-certificates curl file git gnupg jq pkg-config python3 python3-pip \
      python3-venv rsync unzip wget xz-utils zip zstd \
 && apt-get clean
# The base image lets everyone write here, so careful tools refuse to use it.
RUN chmod 755 /home/runner
USER runner
# GitHub has the job's log. Keep the runner's own debug output out of the VPS journal.
ENV ACTIONS_RUNNER_PRINT_LOG_TO_STDOUT=0
# Caches are mounted here. Docker would otherwise create the parents owned by root.
RUN mkdir -p ~/.cargo/registry ~/.cargo/git ~/.gradle/caches ~/.gradle/wrapper \
      ~/.m2/repository ~/.m2/wrapper
