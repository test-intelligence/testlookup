[CmdletBinding()]
param(
    [switch]$Clean,
    [switch]$Lite,
    [switch]$SkipModelPull,
    [switch]$SkipVerify,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$script:RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$ollamaSlmModel = if ($env:OLLAMA_SLM_MODEL) { $env:OLLAMA_SLM_MODEL } else { "qwen2.5:7b-instruct" }
$ollamaLlmModel = if ($env:OLLAMA_LLM_MODEL) { $env:OLLAMA_LLM_MODEL } else { "qwen2.5:14b-instruct-q5_K_M" }
$ollamaEmbeddingModel = if ($env:OLLAMA_EMBEDDING_MODEL) { $env:OLLAMA_EMBEDDING_MODEL } else { "nomic-embed-text:v1.5" }

function Write-Step {
    param([string]$Message)
    Write-Host ""
    Write-Host $Message -ForegroundColor Cyan
}

function Invoke-Step {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Command
    )

    if ($DryRun) {
        Write-Host "[dry-run] $Command"
        return
    }

    Write-Host "+ $Command"
    Invoke-Expression $Command
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code ${LASTEXITCODE}: $Command"
    }
}

function Get-ComposePrefix {
    if ($Lite) {
        return "docker compose -f docker-compose.dev-lite.yml"
    }
    return "docker compose --profile local-llm"
}

function Test-PlaceholderSecrets {
    $envFile = Join-Path $script:RepoRoot ".env"
    if (-not (Test-Path $envFile)) {
        return
    }

    $content = Get-Content -Path $envFile -Raw
    if ($content -match '(?m)^(POSTGRES_PASSWORD|MONGO_PASSWORD|MINIO_SECRET_KEY|APP_SECRET_KEY|JWT_SECRET_KEY|WEBHOOK_SECRET)=(<set-|<your-|change-me-)') {
        Write-Warning @"
.env still contains placeholder secrets.
The API refuses to start on them in production mode. Set real values, or, if this
stack holds no data yet, delete .env and run this script again.
"@
    }
}

function Get-GitBash {
    # Not whatever `bash` is on PATH: System32\bash.exe starts WSL, which has its own files and tools.
    $roots = @()
    $git = Get-Command git -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($git) {
        $roots += Split-Path (Split-Path $git.Source)
    }
    foreach ($base in @($env:ProgramFiles, ${env:ProgramFiles(x86)})) {
        if ($base) { $roots += Join-Path $base "Git" }
    }
    if ($env:LOCALAPPDATA) { $roots += Join-Path $env:LOCALAPPDATA "Programs\Git" }
    foreach ($root in $roots) {
        $candidate = Join-Path $root "bin\bash.exe"
        if (Test-Path $candidate) { return $candidate }
    }
    return $null
}

function New-DevEnvFile {
    $bash = Get-GitBash
    if (-not $bash) {
        throw "Git Bash was not found, and it is needed to generate .env. Install Git for Windows (https://git-scm.com/download/win), or run 'bash scripts/gen-dev-env.sh' from any Bash, then run this script again."
    }
    & $bash "scripts/gen-dev-env.sh"
    if ($LASTEXITCODE -ne 0) {
        # A half-written file would be taken for a finished one by the next run.
        Remove-Item ".env" -ErrorAction SilentlyContinue
        throw "scripts/gen-dev-env.sh failed (exit code $LASTEXITCODE), so .env was not created."
    }
}

function Wait-ForHttp {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Url,
        [Parameter(Mandatory = $true)]
        [string]$Label,
        [int]$MaxAttempts = 60,
        [int]$DelaySeconds = 5
    )

    if ($DryRun) {
        Write-Host "[dry-run] wait for $Label at $Url"
        return
    }

    Write-Host "Waiting for $Label at $Url..."
    for ($attempt = 1; $attempt -le $MaxAttempts; $attempt++) {
        try {
            Invoke-RestMethod -Uri $Url | Out-Null
            Write-Host "$Label is ready."
            return
        } catch {
            Start-Sleep -Seconds $DelaySeconds
        }
    }

    throw "Timed out waiting for $Label at $Url"
}

function Test-DevLogin {
    if ($DryRun) {
        Write-Host "[dry-run] verify POST http://localhost:8000/api/v1/auth/dev-login?role=admin"
        return
    }

    $response = Invoke-RestMethod -Method Post -Uri "http://localhost:8000/api/v1/auth/dev-login?role=admin"
    if (-not $response.access_token) {
        throw "Development quick login did not return an access token."
    }
    Write-Host "Development quick login is working."
}

Push-Location $script:RepoRoot
try {
    Write-Step "Validating prerequisites"
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        throw "Docker is not available in PATH. Install Docker Desktop, Rancher Desktop, or another Docker-compatible runtime first."
    }

    if (-not $DryRun) {
        docker compose version | Out-Null
    } else {
        Write-Host "[dry-run] docker compose version"
    }

    $envPath = Join-Path $script:RepoRoot ".env"
    if (-not (Test-Path $envPath)) {
        if ($DryRun) {
            Write-Host "[dry-run] bash scripts/gen-dev-env.sh"
        } else {
            # Not a copy of .env.example: that is production mode with placeholder
            # secrets, which the API refuses to start on, and Quick Login off.
            New-DevEnvFile
        }
    }

    Test-PlaceholderSecrets

    $compose = Get-ComposePrefix

    if ($Clean) {
        Write-Step "Removing existing containers and volumes"
        Invoke-Step "$compose down -v --remove-orphans"
    }

    Write-Step "Starting the local developer stack"
    Invoke-Step "$compose up -d --build"

    if (-not $SkipVerify) {
        Write-Step "Verifying backend, frontend, and development login"
        Wait-ForHttp -Url "http://localhost:8000/health/live" -Label "backend"
        Wait-ForHttp -Url "http://localhost:3000" -Label "frontend"
        Test-DevLogin
    }

    if (-not $Lite -and -not $SkipModelPull) {
        Write-Step "Pulling pinned local Ollama SLM/LLM pair"
        Invoke-Step "$compose exec -T ollama ollama pull $ollamaSlmModel"
        Invoke-Step "$compose exec -T ollama ollama pull $ollamaLlmModel"
        Invoke-Step "$compose exec -T ollama ollama pull $ollamaEmbeddingModel"
    }

    $stackLabel = if ($Lite) { "lite" } else { "full" }
    Write-Host ""
    Write-Host "TestLookup local $stackLabel developer stack is ready." -ForegroundColor Green
    Write-Host ""
    Write-Host "Useful URLs:"
    Write-Host "  - Dashboard:      http://localhost:3000"
    Write-Host "  - API Docs:       http://localhost:8000/api-docs"
    Write-Host "  - Health:         http://localhost:8000/health/details"
    Write-Host "  - S3 API:         http://localhost:9000  (no web console)"
    if (-not $Lite) {
        Write-Host "  - Flower:         http://localhost:5555"
        Write-Host "  - MCP:            http://localhost:8002/mcp  (SSE: /sse)"
    }
    Write-Host ""
    Write-Host "Helpful follow-up commands:"
    Write-Host "  - docker compose ps"
    Write-Host "  - docker compose logs seed-init --tail 200"
    Write-Host "  - docker compose logs -f backend worker"
    Write-Host "  - make list-llm"
    Write-Host ""
    Write-Host "Login:"
    Write-Host "  - Open the dashboard and use the Quick Login buttons in development mode."
}
finally {
    Pop-Location
}
