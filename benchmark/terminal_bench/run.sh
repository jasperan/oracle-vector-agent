#!/usr/bin/env bash
# Terminal-Bench 2.0 with omp, with and without Oracle Vector Agent.
#
#   benchmark/terminal_bench/run.sh JOB_NAME [more `harbor run` options]
#
# Needs in the environment:
#   TBENCH_OMP         the omp binary to put into the containers
#   TBENCH_PLUGIN      a checkout with `python/.venv`, built to run at /opt/ova
#   TBENCH_GATEWAY     URL of `omp auth-gateway serve`, reachable from a container
#   TBENCH_TOKEN_FILE  a client token of that gateway, limited to the model
#   TBENCH_CONFIG_FILE the config.json that `oracle-vector-agent up` wrote for a throwaway
#                      database, with a host name that a container can reach
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
job="$1"; shift
export PYTHONPATH="$here" OMP_VERSION
OMP_VERSION="$("$TBENCH_OMP" --version)"
model="${TBENCH_MODEL:-anthropic/claude-haiku-5-5}"
config="$(mktemp --suffix=.json)"
trap 'rm -f "$config"' EXIT
# Both arms are in one job, so that they share the same hours on the machine.
cat >"$config" <<JSON
{
  "job_name": "$job",
  "jobs_dir": "${TBENCH_JOBS:-jobs}",
  "agents": [
    {"import_path": "omp_agent:Omp", "model_name": "$model", "kwargs": {"plugin": false}},
    {"import_path": "omp_agent:Omp", "model_name": "$model", "kwargs": {"plugin": true}}
  ],
  "environment": {"mounts": [
    {"type": "bind", "source": "$(dirname "$TBENCH_OMP")", "target": "/opt/omp", "read_only": true},
    {"type": "bind", "source": "$TBENCH_PLUGIN", "target": "/opt/ova", "read_only": true}
  ]}
}
JSON
harbor run --config "$config" --dataset terminal-bench@2.0 --yes "$@"
