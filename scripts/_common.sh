#!/bin/sh
# 共通の実行環境（ルート移動・PYTHONPATH・環境ファイル・Python 実行ランナー）を解決するヘルパー

wcm_init_env() {
  _wcm_script_dir="$(CDPATH= cd -- "$(dirname -- "$1")" && pwd)"
  WCM_ROOT_DIR="$(CDPATH= cd -- "${_wcm_script_dir}/.." && pwd)"
  export WCM_ROOT_DIR
  cd "${WCM_ROOT_DIR}"

  if [ -n "${PYTHONPATH:-}" ]; then
    export PYTHONPATH="${WCM_ROOT_DIR}/src:${PYTHONPATH}"
  else
    export PYTHONPATH="${WCM_ROOT_DIR}/src"
  fi
}

wcm_source_env_file() {
  _env_file="$1"
  set -a
  # shellcheck disable=SC1090
  . "${_env_file}"
  set +a
}

wcm_load_env() {
  if [ -n "${WCM_ENV_FILE:-}" ]; then
    if [ ! -f "${WCM_ENV_FILE}" ]; then
      echo "エラー: WCM_ENV_FILE で指定されたファイルが見つかりません: ${WCM_ENV_FILE}" >&2
      return 1
    fi
    wcm_source_env_file "${WCM_ENV_FILE}"
    return 0
  fi

  if [ -f "${WCM_ROOT_DIR}/.env" ]; then
    wcm_source_env_file "${WCM_ROOT_DIR}/.env"
  fi
  _default_server_env="${HOME}/.config/web-cheacker/server.env"
  if [ -f "${_default_server_env}" ]; then
    wcm_source_env_file "${_default_server_env}"
  fi
}

wcm_exec_python() {
  if [ -x "${WCM_ROOT_DIR}/.venv/bin/python" ]; then
    exec "${WCM_ROOT_DIR}/.venv/bin/python" "$@"
  fi
  if command -v uv >/dev/null 2>&1; then
    exec uv run python "$@"
  fi
  if command -v python3 >/dev/null 2>&1; then
    exec python3 "$@"
  fi
  echo "エラー: Python 実行環境（.venv / uv / python3）が見つかりません。" >&2
  return 127
}
