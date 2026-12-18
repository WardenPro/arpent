# The Coder workspace where `projet run` checks the project: the machine CI's
# jobs run on (ubuntu-latest, Ubuntu 24.04), Python 3.12 and Node 22 as in
# ci.yml. Ubuntu rather than ../Dockerfile's Debian: the visual baselines of
# the E2E step were rendered on CI's Ubuntu, and fonts differ elsewhere.
# Pinned by digest, moved by Dependabot.
FROM node:22-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070 AS node

FROM ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391

# Python (3.12 on 24.04) with venv for .venv, git for the front's contract check, curl
# for the Coder agent and the demo's health check. Versions not pinned: the
# workspace takes Ubuntu's current packages, and a pin would break the build
# at the next point release.
# hadolint ignore=DL3008
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates curl git less procps python3 python3-venv \
 && rm -rf /var/lib/apt/lists/*

# Node and npm from the official image, without a second package manager.
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
 && node --version && npm --version

# Chromium's system libraries and fonts, which need root: the workspace runs
# as `coder` without it. The browser itself is downloaded into each copy by
# `npx playwright install chromium`, at the version frontend/package-lock.json
# holds. This one is that version's list of libraries, and moves with it.
RUN npx --yes playwright@1.66.0 install-deps chromium \
 && rm -rf /var/lib/apt/lists/* /root/.npm
