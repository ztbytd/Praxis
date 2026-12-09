$ErrorActionPreference = 'Stop'
$praxisRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $praxisRoot
$comparisonRoot = Join-Path $praxisRoot 'artifacts/paper-admission-comparison-20261013'
if (-not (Test-Path -LiteralPath $comparisonRoot)) {
    New-Item -ItemType Directory -Path $comparisonRoot | Out-Null
    Copy-Item -LiteralPath 'docs/paper-admission-protocol-20261013.md' -Destination $comparisonRoot
}
$composeArgs = @('compose', '--env-file', 'work/stress-20261011/credentials.env.local', '-p', 'praxis-improve-20261013', '-f', 'deploy/stress-compose.yml', '-f', 'deploy/stress-admission-compose.yml')
$sequence = @(0, 12, 12, 0, 0, 12)
for ($trial = 1; $trial -le $sequence.Count; $trial++) {
    $limit = $sequence[$trial - 1]
    $env:PRAXIS_ADMISSION_LIMIT = [string]$limit
    Write-Output "Trial $trial / 6; admission=$limit"
    $batch = "artifacts/paper-admission-comparison-20261013/trial-$trial-limit-$limit"
    if (-not (Test-Path -LiteralPath "$batch/COMPLETED.json")) {
        if (Test-Path -LiteralPath $batch) { throw 'Incomplete batch exists; do not overwrite' }
        & docker @composeArgs up -d --no-deps --force-recreate --wait api api2
        if ($LASTEXITCODE -ne 0) { throw 'API restart failed' }
        & docker exec -e "PRAXIS_API_ADMISSION_LIMIT=$limit" praxis-improve-20261013-runner-1 python scripts/paper_stress.py --output $batch --levels 256 --warmup 30 --duration 120 --repetitions 1 --batches 4 --soak 0
        if ($LASTEXITCODE -ne 0) { throw "Trial $trial failed; preserve its data" }
    }
    if (-not (Test-Path -LiteralPath "$comparisonRoot/trial-$trial-verified.json")) {
        # Docker emits normal application logs on stderr; Windows PowerShell wraps
        # them as error records. This must not invalidate a completed experiment.
        $ErrorActionPreference = 'Continue'
        & docker logs --timestamps praxis-improve-20261013-api-1 2>&1 | ForEach-Object { "$_" } | Out-File -LiteralPath "$comparisonRoot/trial-$trial-api.log" -Encoding utf8
        & docker logs --timestamps praxis-improve-20261013-api2-1 2>&1 | ForEach-Object { "$_" } | Out-File -LiteralPath "$comparisonRoot/trial-$trial-api2.log" -Encoding utf8
        $ErrorActionPreference = 'Stop'
    }
    & .venv/Scripts/python.exe scripts/verify_paper_stress.py $batch --output "$comparisonRoot/trial-$trial-verified.json"
    if ($LASTEXITCODE -ne 0) { throw "Offline verification failed in trial $trial" }
}
Write-Output 'All six trials completed and independently verified'
