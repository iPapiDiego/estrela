#!/bin/bash
# Install or update the Claude chat window, on macOS or on Linux (see dispatch.sh).
# Usage: scripts/install.sh -h
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd -P)"
# shellcheck source=scripts/dispatch.sh
. "$ROOT/scripts/dispatch.sh"
dispatch "$ROOT" install "$@"
