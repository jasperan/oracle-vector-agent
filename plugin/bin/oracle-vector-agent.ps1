# Run the Oracle Vector Agent CLI that ships in this checkout.
# The hook and MCP commands need Unix sockets: use WSL for those harnesses.
$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "../..")
$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) {
  $candidate = Join-Path $HOME ".local/bin/uv.exe"
  if (Test-Path $candidate) { $uv = $candidate }
}
if (-not $uv) {
  [Console]::Error.WriteLine("oracle-vector-agent needs uv: https://docs.astral.sh/uv/getting-started/installation/")
  exit 1
}
& $uv run --quiet --no-project --python ">=3.11,<3.15" --with-editable (Join-Path $root "python") python -m oracle_vector_agent @args
exit $LASTEXITCODE
