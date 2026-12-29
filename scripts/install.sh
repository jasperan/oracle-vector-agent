#!/usr/bin/env bash
# Connect Oracle Vector Agent to coding agents on this machine.
#
#   scripts/install.sh                      every supported agent found on PATH
#   scripts/install.sh claude codex         only these
#   scripts/install.sh --project pi         into the current project (pi, opencode)
#
# Agents: claude codex gemini qwen cline pi omp opencode dsh crush
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
home="${ORACLE_VECTOR_AGENT_HOME:-$HOME/.oracle-vector-agent}"
name="oracle-vector-agent"
supported=(claude codex gemini qwen cline pi omp opencode dsh crush)
project=0
agents=()

for argument in "$@"; do
  case "$argument" in
    --project) project=1 ;;
    -h | --help)
      sed -n '2,8s/^# \{0,1\}//p' "$0"
      exit 0
      ;;
    *)
      if [[ " ${supported[*]} " != *" $argument "* ]]; then
        echo "unknown agent: $argument (supported: ${supported[*]})" >&2
        exit 2
      fi
      agents+=("$argument")
      ;;
  esac
done

if [ "${#agents[@]}" -eq 0 ]; then
  for agent in "${supported[@]}"; do
    if command -v "$agent" >/dev/null 2>&1; then agents+=("$agent"); fi
  done
fi
if [ "${#agents[@]}" -eq 0 ]; then
  echo "no supported agent found on PATH (supported: ${supported[*]})" >&2
  exit 1
fi

install_claude() {
  claude plugin marketplace add "$root"
  claude plugin install "$name@$name"
}

install_codex() {
  codex plugin marketplace add "$root"
  codex plugin add "$name@$name"
  echo "codex: open /hooks in Codex and trust the two $name hooks; they stay off until then"
}

install_gemini() {
  gemini extensions uninstall "$name" >/dev/null 2>&1 || true
  gemini extensions link "$root/plugin/gemini" --consent
}

install_qwen() {
  qwen extensions uninstall "$name" >/dev/null 2>&1 || true
  # Qwen Code asks for consent and has no flag for it.
  echo y | qwen extensions link "$root/plugin/qwen"
}

install_cline() {
  # Cline copies the checkout, so rerun this after an update.
  cline plugin install "$root" --force
}

install_pi() {
  if [ "$project" -eq 1 ]; then pi install "$root" -l; else pi install "$root"; fi
}

install_omp() {
  omp plugin link "$root"
}

install_opencode() {
  local plugins="${XDG_CONFIG_HOME:-$HOME/.config}/opencode/plugins"
  if [ "$project" -eq 1 ]; then plugins="$PWD/.opencode/plugins"; fi
  mkdir -p "$plugins"
  ln -sfn "$root" "$plugins/$name"
}

install_dsh() {
  # DeepSeek Harness installs plugins per profile: every profile there is, or its web app.
  local folder profiles=()
  for folder in "${DSH_HOME:-$HOME/.dsh}"/profiles/*/; do
    if [ -f "$folder/package.json" ]; then profiles+=("$(basename "$folder")"); fi
  done
  if [ "${#profiles[@]}" -eq 0 ]; then profiles=(web); fi
  for folder in "${profiles[@]}"; do
    dsh plugin --profile "$folder" add "$root" || return 1
  done
}

install_crush() {
  # Crush cannot rewrite its own tool results, so it is set up per MCP server.
  cat <<TEXT
crush: put the proxy in front of each MCP server in crush.json, for example:
  "mcp": {
    "docs": {
      "type": "stdio",
      "command": "$home/bin/$name",
      "args": ["mcp", "--", "<server command>", "<server argument>"]
    }
  }
TEXT
}

failed=0
for agent in "${agents[@]}"; do
  if [ "$project" -eq 1 ] && [ "$agent" != pi ] && [ "$agent" != opencode ]; then
    echo "$agent: --project is not supported; skipped" >&2
    failed=1
  elif ! command -v "$agent" >/dev/null 2>&1; then
    echo "$agent: command not found; skipped" >&2
    failed=1
  elif "install_$agent"; then
    echo "$agent: done"
  else
    echo "$agent: failed" >&2
    failed=1
  fi
done

if [ ! -e "$home/bin/$name" ]; then
  echo
  echo "Next, connect a database: $root/plugin/bin/$name up"
fi
exit "$failed"
