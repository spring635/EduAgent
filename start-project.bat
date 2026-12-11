@echo off
setlocal EnableExtensions

set "ROOT=%~dp0"
set "BACKEND_DIR=%ROOT%backend"
set "FRONTEND_DIR=%ROOT%frontend"
if not defined BACKEND_HOST set "BACKEND_HOST=0.0.0.0"
if not defined BACKEND_PORT set "BACKEND_PORT=8002"
if not defined FRONTEND_HOST set "FRONTEND_HOST=0.0.0.0"
if not defined FRONTEND_PORT set "FRONTEND_PORT=3000"
set "CHECK_ONLY=0"
set "REUSE_EXISTING=0"
set "RESTART_EXISTING=0"
set "BACKEND_SKIP_START=0"
set "FRONTEND_SKIP_START=0"
set "BACKEND_MODE=global"
set "BACKEND_PY=%BACKEND_DIR%\.venv\Scripts\python.exe"
set "PY_EXE="
set "PY_ARGS="

:parse_args
if "%~1"=="" goto args_done
if /I "%~1"=="--check" set "CHECK_ONLY=1" & shift & goto parse_args
if /I "%~1"=="/check" set "CHECK_ONLY=1" & shift & goto parse_args
if /I "%~1"=="--reuse" set "REUSE_EXISTING=1" & shift & goto parse_args
if /I "%~1"=="--restart" set "RESTART_EXISTING=1" & shift & goto parse_args
if /I "%~1"=="--help" goto show_help
if /I "%~1"=="/?" goto show_help
echo [ERROR] Unknown option: %~1
echo Run start-project.bat --help for usage.
exit /b 1

:args_done
if "%REUSE_EXISTING%"=="1" if "%RESTART_EXISTING%"=="1" (
    echo [ERROR] --reuse and --restart cannot be used together.
    exit /b 1
)
goto after_help

:show_help
echo Usage: start-project.bat [--check] [--reuse ^| --restart]
echo.
echo   --check    Validate dependencies and configuration without starting services.
echo   --reuse    Reuse an existing backend/frontend service if its health check passes.
echo   --restart  Stop the process currently listening on the configured ports, then start fresh.
echo.
echo Environment overrides: BACKEND_HOST, BACKEND_PORT, FRONTEND_HOST, FRONTEND_PORT.
echo.
echo By default, occupied service ports are treated as errors to avoid reusing stale code.
exit /b 0

:after_help

title EduAgent Full Stack Launcher

echo.
echo ========================================
echo EduAgent Full Stack Launcher
echo ========================================
echo.

if not exist "%BACKEND_DIR%\app\main.py" (
    echo [ERROR] Backend entry not found: "%BACKEND_DIR%\app\main.py"
    if not "%CHECK_ONLY%"=="1" pause
    exit /b 1
)

if not exist "%BACKEND_DIR%\requirements.txt" (
    echo [ERROR] Backend requirements not found: "%BACKEND_DIR%\requirements.txt"
    if not "%CHECK_ONLY%"=="1" pause
    exit /b 1
)

if not exist "%FRONTEND_DIR%\package.json" (
    echo [ERROR] Frontend package.json not found: "%FRONTEND_DIR%\package.json"
    if not "%CHECK_ONLY%"=="1" pause
    exit /b 1
)

py -3 --version >nul 2>&1
if not errorlevel 1 (
    set "PY_EXE=py"
    set "PY_ARGS=-3"
)

if not defined PY_EXE (
    python --version >nul 2>&1
    if not errorlevel 1 (
        set "PY_EXE=python"
        set "PY_ARGS="
    )
)

if not defined PY_EXE (
    echo [ERROR] Python 3 was not found. Install Python 3 and add it to PATH.
    if not "%CHECK_ONLY%"=="1" pause
    exit /b 1
)

where node.exe >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Node.js was not found. Install Node.js and add it to PATH.
    if not "%CHECK_ONLY%"=="1" pause
    exit /b 1
)

where npm.cmd >nul 2>&1
if errorlevel 1 (
    echo [ERROR] npm was not found. Install npm and add it to PATH.
    if not "%CHECK_ONLY%"=="1" pause
    exit /b 1
)

powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$port=%BACKEND_PORT%; $connections=@(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue); if ($connections.Count -eq 0) { exit 0 }; Write-Host ('[port] Port ' + $port + ' is used by PID(s): ' + (($connections | Select-Object -ExpandProperty OwningProcess -Unique) -join ', ')); exit 1"
if errorlevel 1 (
    echo [backend] Port %BACKEND_PORT% is already in use.
    if "%RESTART_EXISTING%"=="1" (
        echo [backend] Stopping process listening on port %BACKEND_PORT%...
        powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$port=%BACKEND_PORT%; $connections=@(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue); if (-not $connections) { exit 0 }; $pids=@($connections | Select-Object -ExpandProperty OwningProcess -Unique); foreach ($owningPid in $pids) { if (-not $owningPid -or $owningPid -eq $PID) { continue }; try { Stop-Process -Id $owningPid -Force -ErrorAction Stop; Write-Host ('[backend] Stopped PID ' + $owningPid) } catch { Write-Host ('[ERROR] Could not stop PID ' + $owningPid + ': ' + $_.Exception.Message); exit 1 } }; exit 0"
        if errorlevel 1 (
            echo [ERROR] Failed to stop the process using backend port %BACKEND_PORT%.
            echo         Close it manually, then run this script again.
            if not "%CHECK_ONLY%"=="1" pause
            exit /b 1
        )
        powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$port=%BACKEND_PORT%; for ($i=0; $i -lt 20; $i++) { $connections=@(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue); if ($connections.Count -eq 0) { exit 0 }; Start-Sleep -Milliseconds 500 }; exit 1"
        if errorlevel 1 (
            echo [ERROR] Backend port %BACKEND_PORT% is still busy after restart attempt.
            if not "%CHECK_ONLY%"=="1" pause
            exit /b 1
        )
        echo [backend] Port %BACKEND_PORT% is available after restart cleanup.
    ) else if "%REUSE_EXISTING%"=="1" (
        echo [backend] Checking existing service because --reuse was specified...
        powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "try { $response=Invoke-WebRequest -UseBasicParsing -Uri 'http://localhost:%BACKEND_PORT%/api/v1/health' -TimeoutSec 3; if ($response.StatusCode -ge 200 -and $response.StatusCode -lt 500) { exit 0 } else { exit 1 } } catch { exit 1 }" >nul 2>&1
        if errorlevel 1 (
            echo [ERROR] Port %BACKEND_PORT% is in use, but the backend health endpoint did not respond.
            echo         Close the process using port %BACKEND_PORT%, then run this script again.
            if not "%CHECK_ONLY%"=="1" pause
            exit /b 1
        )
        echo [backend] Existing service responded; it will be reused because --reuse was specified.
        set "BACKEND_SKIP_START=1"
    ) else (
        echo [ERROR] Backend port %BACKEND_PORT% is already in use.
        echo         This launcher does not reuse an existing backend by default, to avoid stale code.
        echo         Close the old backend, or run:
        echo           start-project.bat --restart
        echo         To intentionally reuse it, run:
        echo           start-project.bat --reuse
        if not "%CHECK_ONLY%"=="1" pause
        exit /b 1
    )
) else (
    echo [backend] Port %BACKEND_PORT% is available.
)

powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$port=%FRONTEND_PORT%; $connections=@(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue); if ($connections.Count -eq 0) { exit 0 }; Write-Host ('[port] Port ' + $port + ' is used by PID(s): ' + (($connections | Select-Object -ExpandProperty OwningProcess -Unique) -join ', ')); exit 1"
if errorlevel 1 (
    echo [frontend] Port %FRONTEND_PORT% is already in use.
    if "%RESTART_EXISTING%"=="1" (
        echo [frontend] Stopping process listening on port %FRONTEND_PORT%...
        powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$port=%FRONTEND_PORT%; $connections=@(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue); if (-not $connections) { exit 0 }; $pids=@($connections | Select-Object -ExpandProperty OwningProcess -Unique); foreach ($owningPid in $pids) { if (-not $owningPid -or $owningPid -eq $PID) { continue }; try { Stop-Process -Id $owningPid -Force -ErrorAction Stop; Write-Host ('[frontend] Stopped PID ' + $owningPid) } catch { Write-Host ('[ERROR] Could not stop PID ' + $owningPid + ': ' + $_.Exception.Message); exit 1 } }; exit 0"
        if errorlevel 1 (
            echo [ERROR] Failed to stop the process using frontend port %FRONTEND_PORT%.
            echo         Close it manually, then run this script again.
            if not "%CHECK_ONLY%"=="1" pause
            exit /b 1
        )
        powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$port=%FRONTEND_PORT%; for ($i=0; $i -lt 20; $i++) { $connections=@(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue); if ($connections.Count -eq 0) { exit 0 }; Start-Sleep -Milliseconds 500 }; exit 1"
        if errorlevel 1 (
            echo [ERROR] Frontend port %FRONTEND_PORT% is still busy after restart attempt.
            if not "%CHECK_ONLY%"=="1" pause
            exit /b 1
        )
        echo [frontend] Port %FRONTEND_PORT% is available after restart cleanup.
    ) else if "%REUSE_EXISTING%"=="1" (
        echo [frontend] Checking existing service because --reuse was specified...
        powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "try { $response=Invoke-WebRequest -UseBasicParsing -Uri 'http://localhost:%FRONTEND_PORT%/' -TimeoutSec 3; if ($response.StatusCode -ge 200 -and $response.StatusCode -lt 500) { exit 0 } else { exit 1 } } catch { exit 1 }" >nul 2>&1
        if errorlevel 1 (
            echo [ERROR] Port %FRONTEND_PORT% is in use, but the frontend page did not respond.
            echo         Close the process using port %FRONTEND_PORT%, then run this script again.
            if not "%CHECK_ONLY%"=="1" pause
            exit /b 1
        )
        echo [frontend] Existing service responded; it will be reused because --reuse was specified.
        set "FRONTEND_SKIP_START=1"
    ) else (
        echo [ERROR] Frontend port %FRONTEND_PORT% is already in use.
        echo         This launcher does not reuse an existing frontend by default, to avoid stale code.
        echo         Close the old frontend, or run:
        echo           start-project.bat --restart
        echo         To intentionally reuse it, run:
        echo           start-project.bat --reuse
        if not "%CHECK_ONLY%"=="1" pause
        exit /b 1
    )
) else (
    echo [frontend] Port %FRONTEND_PORT% is available.
)

powershell.exe -NoProfile -ExecutionPolicy Bypass -Command ^
    "$envPath='%BACKEND_DIR%\.env';" ^
    "$kv=@{};" ^
    "if (Test-Path -LiteralPath $envPath) { Get-Content -LiteralPath $envPath -Encoding UTF8 | ForEach-Object { $line=$_.Trim(); if (-not $line -or $line.StartsWith('#') -or -not $line.Contains('=')) { return }; $parts=$line.Split('=',2); $name=$parts[0].Trim(); $value=$parts[1].Trim().Trim([char]34).Trim([char]39); if ($name) { $kv[$name]=$value } } };" ^
    "function Get-Config([string]$key) { if ($kv.ContainsKey($key) -and [string]$kv[$key]) { return [string]$kv[$key] }; $envValue=[Environment]::GetEnvironmentVariable($key,'Process'); if ($envValue) { return $envValue }; return '' };" ^
    "$provider=(Get-Config 'LLM_PROVIDER').Trim().ToLowerInvariant();" ^
    "if ($provider -eq 'none' -or $provider -eq '') { Write-Host '[WARN] LLM_PROVIDER=none; generation will use seed/mock only if configured.'; exit 0 };" ^
    "if ($provider -eq 'ollama') {" ^
    "    $model=(Get-Config 'OLLAMA_MODEL').Trim(); if (-not $model) { $model=(Get-Config 'LLM_MODEL').Trim() }; if (-not $model) { $model='deepseek-r1:8b-llama-distill-q4_K_M' };" ^
    "    $baseUrl=(Get-Config 'OLLAMA_BASE_URL').Trim(); if (-not $baseUrl) { $baseUrl=(Get-Config 'LLM_BASE_URL').Trim() }; if (-not $baseUrl) { $baseUrl='http://localhost:11434/v1' };" ^
    "    $apiBase=$baseUrl.TrimEnd('/'); if ($apiBase.ToLowerInvariant().EndsWith('/v1')) { $apiBase=$apiBase.Substring(0,$apiBase.Length-3) };" ^
    "    $versionUrl=$apiBase + '/api/version'; $tagsUrl=$apiBase + '/api/tags';" ^
    "    Write-Host ('[backend] LLM_PROVIDER=ollama; checking Ollama at ' + $apiBase + ' ...');" ^
    "    try { Invoke-RestMethod -Uri $versionUrl -TimeoutSec 3 | Out-Null } catch { Write-Host ('[ERROR] Ollama is not available: ' + $versionUrl); Write-Host '        Start Ollama first, then run this script again.'; exit 1 };" ^
    "    try { $tags=Invoke-RestMethod -Uri $tagsUrl -TimeoutSec 5 } catch { Write-Host ('[ERROR] Could not read Ollama model list: ' + $tagsUrl); exit 1 };" ^
    "    $names=@(); if ($tags.models) { $names=@($tags.models | ForEach-Object { $_.name }) };" ^
    "    if ($names -notcontains $model) { Write-Host ('[ERROR] Ollama model not found: ' + $model); if ($names.Count -gt 0) { Write-Host '[backend] Available Ollama models:'; $names | ForEach-Object { Write-Host ('  - ' + $_) } }; Write-Host ('        Run: ollama pull ' + $model); exit 1 };" ^
    "    Write-Host ('[backend] Ollama is ready. Model: ' + $model); exit 0" ^
    "};" ^
    "if ($provider -in @('openai_compatible','openai-compatible')) {" ^
    "    $apiKey=(Get-Config 'OPENAI_COMPATIBLE_API_KEY').Trim();" ^
    "    $model=(Get-Config 'OPENAI_COMPATIBLE_MODEL').Trim(); if (-not $model) { $model=(Get-Config 'LLM_MODEL').Trim() };" ^
    "    $baseUrl=(Get-Config 'OPENAI_COMPATIBLE_BASE_URL').Trim(); if (-not $baseUrl) { $baseUrl=(Get-Config 'LLM_BASE_URL').Trim() };" ^
    "    if (-not $apiKey) { Write-Host '[WARN] OPENAI_COMPATIBLE_API_KEY is not set. Generation will fail.'; exit 0 };" ^
    "    if (-not $model) { $model='unknown-model'; Write-Host ('[WARN] Model not specified; using: ' + $model) };" ^
    "    Write-Host ('[backend] LLM_PROVIDER=' + $provider + '; model=' + $model + '; base=' + $baseUrl);" ^
    "    try { $test=Invoke-RestMethod -Uri ($baseUrl.TrimEnd('/') + '/models') -Method Get -Headers @{Authorization='Bearer ' + $apiKey} -TimeoutSec 10; Write-Host ('[backend] Provider API is reachable.'); exit 0 } catch { Write-Host ('[WARN] Could not reach provider API: ' + $baseUrl); Write-Host '        The server will still start; generation may fail if the provider is unavailable.'; exit 0 };" ^
    "};" ^
    "exit 0"
if errorlevel 1 (
    if not "%CHECK_ONLY%"=="1" pause
    exit /b 1
)

if exist "%BACKEND_PY%" (
    set "BACKEND_MODE=venv"
    "%BACKEND_PY%" -c "import fastapi, uvicorn, sqlalchemy, alembic, multipart" >nul 2>&1
    if errorlevel 1 (
        echo [backend] Installing Python dependencies in existing virtual environment...
        "%BACKEND_PY%" -m pip install -r "%BACKEND_DIR%\requirements.txt"
        if errorlevel 1 (
            if not "%CHECK_ONLY%"=="1" pause
            exit /b 1
        )
    ) else (
        echo [backend] Python virtual environment is ready.
    )
) else (
    %PY_EXE% %PY_ARGS% -c "import fastapi, uvicorn, sqlalchemy, alembic, multipart" >nul 2>&1
    if errorlevel 1 (
        echo [backend] Creating Python virtual environment...
        %PY_EXE% %PY_ARGS% -m venv "%BACKEND_DIR%\.venv"
        if errorlevel 1 (
            if not "%CHECK_ONLY%"=="1" pause
            exit /b 1
        )

        set "BACKEND_MODE=venv"
        echo [backend] Installing Python dependencies...
        "%BACKEND_PY%" -m pip install -r "%BACKEND_DIR%\requirements.txt"
        if errorlevel 1 (
            if not "%CHECK_ONLY%"=="1" pause
            exit /b 1
        )
    ) else (
        echo [backend] Global Python dependencies are ready.
    )
)

echo [backend] Applying database migrations...
pushd "%BACKEND_DIR%" >nul
if /I "%BACKEND_MODE%"=="venv" (
    "%BACKEND_PY%" -m alembic upgrade head
) else (
    %PY_EXE% %PY_ARGS% -m alembic upgrade head
)
if errorlevel 1 (
    popd >nul
    if not "%CHECK_ONLY%"=="1" pause
    exit /b 1
)
popd >nul

if exist "%FRONTEND_DIR%\node_modules" (
    echo [frontend] node_modules is ready.
) else (
    echo [frontend] Installing npm dependencies...
    pushd "%FRONTEND_DIR%" >nul
    call npm.cmd install
    if errorlevel 1 (
        popd >nul
        if not "%CHECK_ONLY%"=="1" pause
        exit /b 1
    )
    popd >nul
)

if "%CHECK_ONLY%"=="1" (
    echo.
    echo [OK] Check completed. No services were started.
    echo.
    echo Done.
    exit /b 0
)

echo.

rem 学员演示口令为公开口令，可安全兜底。
if not defined DEMO_STUDENT_PASSWORD set "DEMO_STUDENT_PASSWORD=EduAgent@2026"
rem 管理端口令刻意不做兜底：学员口令是公开的，管理端必须使用另一组口令。
rem 请在 backend\.env 或环境变量中单独设置 DEMO_ADMIN_PASSWORD。
if not defined RAG_DEMO_SEED_PASSWORD set "RAG_DEMO_SEED_PASSWORD=%DEMO_STUDENT_PASSWORD%"
echo [seed] Seeding demo accounts (student demo password is public; admin requires its own password)...
pushd "%BACKEND_DIR%" >nul
set "ENABLE_RAG_DEMO_SEED=false"
"%BACKEND_PY%" scripts/seed_demo_data.py
if errorlevel 1 (
    echo [seed] Legacy account seeding failed.
    echo         Set DEMO_ADMIN_PASSWORD (different from the public student password) in backend\.env.
    popd >nul
    pause
    exit /b 1
)
popd >nul

echo [seed] Creating RAG demo profiles (demo_rag_beginner / demo_rag_developer / demo_rag_operator)...
pushd "%BACKEND_DIR%" >nul
set "ENABLE_RAG_DEMO_SEED=true"
"%BACKEND_PY%" scripts/seed_demo_data.py
if errorlevel 1 (
    echo [WARN] RAG demo profile seeding encountered an issue.
    echo         This is normal on re-runs if profiles already exist.
    popd >nul
)
popd >nul



if not defined KNOWLEDGE_BASE_PATH set "KNOWLEDGE_BASE_PATH=%BACKEND_DIR%\app\data\knowledge_base\competition_rag_v1"

echo.
echo [start] Backend:  http://localhost:%BACKEND_PORT%/api/v1/health
if "%BACKEND_SKIP_START%"=="1" echo [start] Backend already appears to be running; skip new backend window.
if not "%BACKEND_SKIP_START%"=="1" if /I "%BACKEND_MODE%"=="venv" start "EduAgent Backend :%BACKEND_PORT%" /D "%BACKEND_DIR%" cmd /k "set "KNOWLEDGE_BASE_PATH=%KNOWLEDGE_BASE_PATH%"&& "%BACKEND_PY%" -m uvicorn app.main:app --host %BACKEND_HOST% --port %BACKEND_PORT% --reload --log-level debug"
if not "%BACKEND_SKIP_START%"=="1" if /I not "%BACKEND_MODE%"=="venv" start "EduAgent Backend :%BACKEND_PORT%" /D "%BACKEND_DIR%" cmd /k "set "KNOWLEDGE_BASE_PATH=%KNOWLEDGE_BASE_PATH%"&& %PY_EXE% %PY_ARGS% -m uvicorn app.main:app --host %BACKEND_HOST% --port %BACKEND_PORT% --reload --log-level debug"

echo [start] Frontend: http://localhost:%FRONTEND_PORT%/
if "%FRONTEND_SKIP_START%"=="1" echo [start] Frontend already appears to be running; skip new frontend window.
if not "%FRONTEND_SKIP_START%"=="1" start "EduAgent Frontend :%FRONTEND_PORT%" /D "%FRONTEND_DIR%" cmd /k "npm.cmd run dev -- --host %FRONTEND_HOST% --port %FRONTEND_PORT%"

echo.
echo Services are starting in separate windows.
echo This window will open the frontend page in a few seconds.
timeout /t 3 /nobreak >nul
start "" "http://localhost:%FRONTEND_PORT%/"

echo.
echo Done.
exit /b 0







