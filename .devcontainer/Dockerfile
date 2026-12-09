# Development image for the devcontainer (VS Code, Coder/envbuilder, Codespaces):
# Python 3.12 as in production, Node for the SPA, a sudo-capable user.
# Same pinned bases as deploy/Dockerfile, moved by Dependabot: a tag can be
# re-pointed under us, a digest cannot.
FROM node:26-slim@sha256:0266f6c9d930c7e62881a56f737231ea23fc02b0e96703da0784a09032f71389 AS node

FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

# git and ssh for the repository, curl for the Coder agent, libatomic1 and
# libstdc++6 for the node binary copied below, sudo so that
# `playwright install --with-deps` can add Chromium's system libraries.
# Versions not pinned: a dev box takes Debian's current packages, and a pin
# would break the build at the next point release.
# hadolint ignore=DL3008
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      bash-completion ca-certificates curl git less libatomic1 libstdc++6 openssh-client procps sudo \
 && rm -rf /var/lib/apt/lists/*

# Node and npm from the official image, without a second package manager.
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
 && node --version && npm --version

# uid 1000: the owner of the bind-mounted workspace on most hosts (Unraid's
# Coder included), so files created in the container stay editable outside.
RUN useradd --create-home --uid 1000 --shell /bin/bash dev \
 && echo "dev ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/dev \
 && chmod 0440 /etc/sudoers.d/dev

USER 1000
