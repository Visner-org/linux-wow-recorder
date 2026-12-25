#!/bin/bash
# Builds the chat cover (src/linux_wow_recorder/cover/cover.c) for the packages, next to its
# source; pyproject.toml puts it in the wheel. The package scripts run this. Needs gcc.
set -euo pipefail
cd "$(dirname "$0")/../src/linux_wow_recorder/cover"
cc -std=c11 -O2 -shared -fPIC -Wall -Werror -s cover.c -o "cover-$(uname -m).so" -ldl
ls -1 cover-*.so
