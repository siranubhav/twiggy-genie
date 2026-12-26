# Starts a throwaway local Postgres for the tests (port 55432), so they never touch Neon.
# Needs the PostgreSQL bin folder on PATH. Usage:
#   powershell -ExecutionPolicy Bypass -File scripts\test_db.ps1         (start)
#   powershell -ExecutionPolicy Bypass -File scripts\test_db.ps1 -Stop   (stop)
param([switch]$Stop)

$data = Join-Path $PSScriptRoot "..\.pgtest"

if ($Stop) {
    pg_ctl -D $data -m fast -w stop
    exit $LASTEXITCODE
}
if (-not (Test-Path (Join-Path $data "PG_VERSION"))) {
    # "trust" means no password. That is fine here: it listens on this machine only.
    initdb -D $data -U twiggy -A trust -E UTF8 | Out-Null
}
pg_ctl -D $data -o "-p 55432 -h 127.0.0.1" -l (Join-Path $data "server.log") -w start
exit $LASTEXITCODE
