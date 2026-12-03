#!/bin/sh
set -eu

# shellcheck source=scripts/_common.sh
. "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)/_common.sh"
wcm_init_env "$0"
wcm_load_env

_wants_help=0
_has_host=0
_has_port=0
for _arg in "$@"; do
  case "${_arg}" in
    -h|--help) _wants_help=1 ;;
    --host|--host=*) _has_host=1 ;;
    --port|--port=*) _has_port=1 ;;
  esac
done

if [ "${_wants_help}" -eq 0 ] \
  && [ -z "${WCM_AUTH_TOKEN:-}" ] \
  && [ -z "${WCM_AUTH_PASSWORD:-}" ] \
  && [ -z "${WCM_AUTH_PASSWORD_HASH:-}" ]; then
  cat >&2 <<'EOF'
エラー: Web API サーバーの認証設定が未設定のため起動できません（フェイルクローズ）。
以下のいずれかを環境変数、または ~/.config/web-cheacker/server.env（または .env）に設定してください:
  - WCM_AUTH_PASSWORD_HASH（PBKDF2 ハッシュ、推奨）
  - WCM_AUTH_PASSWORD
  - WCM_AUTH_TOKEN
EOF
  exit 1
fi

if [ "${_has_port}" -eq 0 ] && [ -n "${WCM_PORT:-}" ]; then
  set -- --port "${WCM_PORT}" "$@"
fi
if [ "${_has_host}" -eq 0 ] && [ -n "${WCM_HOST:-}" ]; then
  set -- --host "${WCM_HOST}" "$@"
fi

wcm_exec_python -m web_api.server "$@"
