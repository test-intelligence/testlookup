#!/usr/bin/env bash
# lib-config.sh — shared by deploy-openshift-artifactory.sh and mirror-images.sh.

# load_config_file FILE: source FILE (shell syntax, every assignment exported)
# without letting it replace a variable the environment already set. An empty
# value counts as set. PATH is the one exception: a config file may extend it.
load_config_file() {
  local name
  local -A before=()
  while IFS= read -r name; do
    case "$name" in _|PATH|*[!A-Za-z0-9_]*) continue ;; esac
    before["$name"]="${!name-}"
  done < <(compgen -e)
  # shellcheck disable=SC1090
  set -a; . "$1"; set +a
  for name in "${!before[@]}"; do
    [ "${!name-}" = "${before[$name]}" ] || export "$name=${before[$name]}"
  done
}
