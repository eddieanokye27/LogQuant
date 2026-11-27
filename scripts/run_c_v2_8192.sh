#!/bin/zsh
# Credential file contents are never read by Codex tools or retained in artifacts.
unsetopt verbose xtrace
set -eu
cd "${0:A:h:h}"
if [[ ! -f "$HOME/.config/logquant/api-key.sh" || ! -r "$HOME/.config/logquant/api-key.sh" ]]; then
  print -r -- '{"status":"credential_file_unavailable","calls":0}'
  exit 3
fi
set -a
if ! source "$HOME/.config/logquant/api-key.sh" >/dev/null 2>&1; then
  unsetopt verbose xtrace
  print -r -- '{"status":"credential_file_load_failed","calls":0}'
  exit 3
fi
unsetopt verbose xtrace
set +a
export OPENAI_API_KEY
unset OPENAI_LOG
exec .venv/bin/python -m study_v1.c_v2_execute --live
