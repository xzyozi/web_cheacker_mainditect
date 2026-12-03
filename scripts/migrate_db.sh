#!/bin/sh
set -eu

# shellcheck source=scripts/_common.sh
. "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)/_common.sh"
wcm_init_env "$0"
wcm_load_env

wcm_exec_python -m storage.migrate_cli "$@"
