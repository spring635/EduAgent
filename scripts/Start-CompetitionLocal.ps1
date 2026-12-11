[CmdletBinding()]
param(
    [ValidateSet('Preflight', 'Start')]
    [string]$Action = 'Preflight',
    [string]$ProviderBaseUrl,
    [string]$ProviderModel,
    [string]$ProviderKeyFile,
    [string]$FixturePasswordFile,
    [string]$CompetitionDemoPricingVersion,
    [long]$CompetitionDemoInputCnyMicrosPerMillionTokens,
    [long]$CompetitionDemoOutputCnyMicrosPerMillionTokens,
    [int]$ApiPort = 8000,
    [int]$WorkerHealthPort = 8091,
    [int]$FrontendPort = 5173,
    [string]$RuntimeRoot = (Join-Path $PSScriptRoot '..\.competition-runtime')
)

$ErrorActionPreference = 'Stop'
$projectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$backendRoot = Join-Path $projectRoot 'backend'
$frontendRoot = Join-Path $projectRoot 'frontend'
$venvPython = Join-Path $backendRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
    throw 'Project Python virtual environment is missing. Complete the handoff dependency installation first.'
}
$python = [System.IO.Path]::GetFullPath($venvPython)
$npm = (Get-Command npm.cmd -ErrorAction Stop).Source
$resolvedRuntimeRoot = [System.IO.Path]::GetFullPath($RuntimeRoot)
New-Item -ItemType Directory -Path $resolvedRuntimeRoot -Force | Out-Null
$logRoot = Join-Path $resolvedRuntimeRoot 'logs'
New-Item -ItemType Directory -Path $logRoot -Force | Out-Null
$artifactRoot = Join-Path $resolvedRuntimeRoot 'artifacts'
New-Item -ItemType Directory -Path $artifactRoot -Force | Out-Null

$databasePath = Join-Path $resolvedRuntimeRoot 'competition-demo.sqlite3'
$databaseUrlPath = $databasePath.Replace('\', '/')
$env:APP_ENV = 'competition_local'
$env:DATABASE_URL = "sqlite:///$databaseUrlPath"
$env:ARTIFACT_STORAGE_ROOT = $artifactRoot
$env:KNOWLEDGE_BASE_ID = 'eduagent-competition-rag-demo'
$env:KNOWLEDGE_DATA_SCOPE = 'demo'
$env:KNOWLEDGE_INDEX_KEY = 'competition-keyword-v1'
$env:KNOWLEDGE_BASE_PATH = Join-Path $backendRoot 'app\data\knowledge_base\competition_rag_v1'
$env:KNOWLEDGE_RETRIEVAL_MODE = 'keyword'
$env:EMBEDDING_PROVIDER = 'none'
$env:RERANKER_PROVIDER = 'none'
$env:TTS_ENABLED = 'false'
$env:TTS_PROVIDER = 'none'
$env:VOICE_PROVIDER = 'none'
$env:TUTOR_PROVIDER = 'none'
$env:PBL_ENABLED = 'false'
$env:STORM_ENABLED = 'false'
$env:LLM_MAX_ATTEMPTS = '1'
$env:LLM_TASK_MAX_MODEL_REPAIRS = '6'
$env:LLM_STRUCTURED_MAX_LOCAL_REPAIRS = '1'
$env:LLM_STRUCTURED_MAX_MODEL_REPAIRS = '0'
$env:LLM_TASK_MAX_PROVIDER_REQUESTS = '24'
$env:COMPETITION_DEMO_BUDGET_CNY_MICROS = '30000000'
$env:COMPETITION_DEMO_MAX_PHYSICAL_DISPATCHES = '72'
$env:GENERATION_WORKER_ENABLED = 'true'
$env:GENERATION_WORKER_EXTERNAL = 'true'
$env:GENERATION_WORKER_HEALTH_URL = "http://127.0.0.1:$WorkerHealthPort/internal/v1/health"

if ($Action -eq 'Preflight') {
    $env:LLM_PROVIDER = 'none'
    Push-Location $backendRoot
    try {
        & $python scripts/competition_demo_preflight.py --api-port $ApiPort
        if ($LASTEXITCODE -ne 0) { throw 'competition-local preflight failed' }
    }
    finally {
        Pop-Location
    }
    exit 0
}

foreach ($required in @(
    $ProviderBaseUrl,
    $ProviderModel,
    $ProviderKeyFile,
    $FixturePasswordFile,
    $CompetitionDemoPricingVersion
)) {
    if ([string]::IsNullOrWhiteSpace($required)) {
        throw 'Start requires ProviderBaseUrl, ProviderModel, ProviderKeyFile, FixturePasswordFile and CompetitionDemoPricingVersion.'
    }
}
if ($CompetitionDemoInputCnyMicrosPerMillionTokens -le 0 -or $CompetitionDemoOutputCnyMicrosPerMillionTokens -le 0) {
    throw 'Start requires positive CompetitionDemoInputCnyMicrosPerMillionTokens and CompetitionDemoOutputCnyMicrosPerMillionTokens.'
}
if (-not (Test-Path -LiteralPath $ProviderKeyFile -PathType Leaf)) {
    throw 'ProviderKeyFile does not exist.'
}
if (-not (Test-Path -LiteralPath $FixturePasswordFile -PathType Leaf)) {
    throw 'FixturePasswordFile does not exist.'
}

$workerTokenPath = Join-Path $resolvedRuntimeRoot 'worker-health.token'
if (-not (Test-Path -LiteralPath $workerTokenPath -PathType Leaf)) {
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
    [Convert]::ToBase64String($bytes) | Set-Content -LiteralPath $workerTokenPath -Encoding utf8 -NoNewline
}
$env:GENERATION_WORKER_HEALTH_TOKEN_FILE = $workerTokenPath
$env:LLM_PROVIDER = 'openai_compatible'
$env:OPENAI_COMPATIBLE_BASE_URL = $ProviderBaseUrl
$env:OPENAI_COMPATIBLE_MODEL = $ProviderModel
$env:OPENAI_COMPATIBLE_API_KEY_FILE = [System.IO.Path]::GetFullPath($ProviderKeyFile)
$env:COMPETITION_DEMO_PRICING_VERSION = $CompetitionDemoPricingVersion
$env:COMPETITION_DEMO_INPUT_CNY_MICROS_PER_MILLION_TOKENS = [string]$CompetitionDemoInputCnyMicrosPerMillionTokens
$env:COMPETITION_DEMO_OUTPUT_CNY_MICROS_PER_MILLION_TOKENS = [string]$CompetitionDemoOutputCnyMicrosPerMillionTokens

Push-Location $backendRoot
try {
    & $python -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw 'competition-local database migration failed' }
    & $python scripts/provision_competition_rag_demo.py --database-url $env:DATABASE_URL --fixture-password-file $FixturePasswordFile --confirm-disposable-sqlite
    if ($LASTEXITCODE -ne 0) { throw 'competition fixture provisioning failed' }
    & $python scripts/competition_demo_preflight.py --api-port $ApiPort
    if ($LASTEXITCODE -ne 0) { throw 'competition-local port preflight failed' }
    # This performs the complete, database-backed zero-dispatch check after
    # provision. It does not create tasks or contact the configured Provider.
    & $python scripts/competition_demo_runner.py --preflight --session-id 'competition-local-preflight-001'
    if ($LASTEXITCODE -ne 0) { throw 'competition-local database preflight failed' }
}
finally {
    Pop-Location
}

$backendStdout = Join-Path $logRoot 'backend.stdout.log'
$backendStderr = Join-Path $logRoot 'backend.stderr.log'
$workerStdout = Join-Path $logRoot 'worker.stdout.log'
$workerStderr = Join-Path $logRoot 'worker.stderr.log'
$frontendStdout = Join-Path $logRoot 'frontend.stdout.log'
$frontendStderr = Join-Path $logRoot 'frontend.stderr.log'
Start-Process -FilePath $python -WorkingDirectory $backendRoot -ArgumentList @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', $ApiPort) -WindowStyle Hidden -RedirectStandardOutput $backendStdout -RedirectStandardError $backendStderr | Out-Null
Start-Process -FilePath $python -WorkingDirectory $backendRoot -ArgumentList @('-m', 'scripts.run_generation_worker', '--health-host', '127.0.0.1', '--health-port', $WorkerHealthPort) -WindowStyle Hidden -RedirectStandardOutput $workerStdout -RedirectStandardError $workerStderr | Out-Null
$env:VITE_API_PROXY_TARGET = "http://127.0.0.1:$ApiPort"
Start-Process -FilePath $npm -WorkingDirectory $frontendRoot -ArgumentList @('run', 'dev', '--', '--host', '127.0.0.1', '--port', $FrontendPort) -WindowStyle Hidden -RedirectStandardOutput $frontendStdout -RedirectStandardError $frontendStderr | Out-Null

Write-Output "Competition-local processes started. API: http://127.0.0.1:$ApiPort ; UI: http://127.0.0.1:$FrontendPort"
Write-Output "Run the separate competition demo runner only after confirming the provider budget. Logs: $logRoot"
