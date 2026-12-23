#Requires -Version 5.1
<#
.SYNOPSIS
  story-motion-studio 0 基础一键隔离安装脚本（Windows PowerShell）
  支持免 Git 自动下载 ZIP、国内镜像自动兜底，自动注册 Claude Code / Codex / Cursor / Antigravity 技能链接。
  所有文件严格归拢在同一根目录并记录到 .install-manifest.json，随时可用 uninstall.ps1 一键 0 残留彻底卸载。

.EXAMPLE
  irm https://raw.githubusercontent.com/yangmuye103/story-motion-studio/main/install.ps1 | iex
#>

$ErrorActionPreference = "Stop"

$OwnerRepo = "yangmuye103/story-motion-studio"
$RepoUrl   = "https://github.com/$OwnerRepo.git"
$ZipUrl    = "https://github.com/$OwnerRepo/archive/refs/heads/main.zip"
$SkillName = "story-motion-studio"
$BaseDir   = if ($env:STORY_MOTION_HOME) { $env:STORY_MOTION_HOME } else { Join-Path $env:USERPROFILE ".agents\skills\$SkillName" }

Write-Host ""
Write-Host "================================================================" -ForegroundColor Cyan
Write-Host "  story-motion-studio · 0 基础一键隔离安装 (Windows)" -ForegroundColor Cyan
Write-Host "================================================================" -ForegroundColor Cyan

# 1. Check prerequisites (Git is optional: falls back to ZIP download)
$gitCmd = Get-Command git -ErrorAction SilentlyContinue

$pyCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pyCmd) { $pyCmd = Get-Command py -ErrorAction SilentlyContinue }
if (-not $pyCmd) {
    Write-Host "[ERROR] 未检测到 Python 3.10+。请复制执行下方命令安装后再重跑本脚本：" -ForegroundColor Red
    Write-Host "  winget install -e --id Python.Python.3.12" -ForegroundColor Yellow
    Write-Host "  （或前往 https://www.python.org/downloads/ 下载，勾选 Add Python to PATH）" -ForegroundColor Gray
    exit 1
}

$nodeCmd = Get-Command node -ErrorAction SilentlyContinue
if (-not $nodeCmd) {
    Write-Host "[WARN ] 未检测到 Node.js 18+（逐帧渲染视频需要，仅给已有 MP4 配音可忽略）。一键安装：" -ForegroundColor Yellow
    Write-Host "  winget install -e --id OpenJS.NodeJS.LTS" -ForegroundColor Yellow
}

# 2. Clone / update via git, or download ZIP archive when git is absent
$parentDir = Split-Path -Parent $BaseDir
if (-not (Test-Path -LiteralPath $parentDir)) {
    New-Item -ItemType Directory -Force -Path $parentDir | Out-Null
}

if (Test-Path -LiteralPath (Join-Path $BaseDir ".git")) {
    if ($gitCmd) {
        Write-Host "-> [1/4] 检测到已安装，正在更新代码与素材: $BaseDir" -ForegroundColor Green
        git -C $BaseDir pull --ff-only origin main
    } else {
        Write-Host "-> [1/4] 检测到已安装目录（无 git），跳过更新并补齐依赖: $BaseDir" -ForegroundColor Yellow
    }
} elseif (Test-Path -LiteralPath $BaseDir) {
    $item = Get-Item -LiteralPath $BaseDir -Force
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -and $gitCmd) {
        Write-Host "-> [1/4] 检测到已有技能链接 ($BaseDir)，正在更新目标仓库..." -ForegroundColor Green
        git -C $BaseDir pull --ff-only origin main
    } else {
        Write-Host "[WARN ] 目标目录已存在且非 Git 仓库: $BaseDir，跳过下载并直接补齐隔离依赖。" -ForegroundColor Yellow
    }
} elseif ($gitCmd) {
    Write-Host "-> [1/4] 正在克隆完整技能与离线素材库到: $BaseDir" -ForegroundColor Green
    git clone --depth 1 $RepoUrl $BaseDir
} else {
    Write-Host "-> [1/4] 未检测到 git，改为自动下载 ZIP 压缩包到: $BaseDir" -ForegroundColor Green
    $tmpRoot = Join-Path $env:TEMP ("sms_dl_" + [guid]::NewGuid().ToString("N"))
    $tmpZip  = Join-Path $tmpRoot "main.zip"
    New-Item -ItemType Directory -Force -Path $tmpRoot | Out-Null
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $ZipUrl -OutFile $tmpZip -UseBasicParsing
        Expand-Archive -LiteralPath $tmpZip -DestinationPath $tmpRoot -Force
        $extracted = Get-ChildItem -LiteralPath $tmpRoot -Directory | Select-Object -First 1
        if (-not $extracted) { throw "解压失败：未找到仓库目录" }
        Move-Item -LiteralPath $extracted.FullName -Destination $BaseDir
    } finally {
        if (Test-Path -LiteralPath $tmpRoot) {
            Remove-Item -LiteralPath $tmpRoot -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

$realTarget = (Get-Item -LiteralPath $BaseDir -Force).Target
if ($realTarget) {
    if ($realTarget -is [Array]) { $realTarget = $realTarget[0] }
    $CanonicalDir = $realTarget
} else {
    $CanonicalDir = (Resolve-Path -LiteralPath $BaseDir).Path
}

# 3. Link into common Agent skill directories (Junction needs NO admin rights on Windows)
Write-Host "-> [2/4] 注册 Agent 技能链接 (Claude Code / Codex / Cursor / Antigravity)..." -ForegroundColor Green
$LinkCandidates = @(
    (Join-Path $env:USERPROFILE ".claude\skills\$SkillName"),
    (Join-Path $env:USERPROFILE ".codex\skills\$SkillName"),
    (Join-Path $env:USERPROFILE ".cursor\skills\$SkillName"),
    (Join-Path $env:USERPROFILE ".gemini\config\skills\$SkillName")
)

$ManagedLinks = @()
if ((Get-Item -LiteralPath $BaseDir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    $ManagedLinks += $BaseDir
}

foreach ($linkPath in $LinkCandidates) {
    $linkParent = Split-Path -Parent $linkPath
    if (-not (Test-Path -LiteralPath $linkParent)) {
        New-Item -ItemType Directory -Force -Path $linkParent | Out-Null
    }
    if (Test-Path -LiteralPath $linkPath) {
        $li = Get-Item -LiteralPath $linkPath -Force
        $resolved = (Resolve-Path -LiteralPath $linkPath).Path
        if ($resolved -ieq $CanonicalDir) {
            Write-Host "  [LINK] 已就绪: $linkPath" -ForegroundColor DarkGray
            if ($li.Attributes -band [IO.FileAttributes]::ReparsePoint) { $ManagedLinks += $linkPath }
            continue
        }
        if ($li.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            Write-Host "  [SKIP] 已有其他链接: $linkPath" -ForegroundColor DarkGray
        } else {
            Write-Host "  [SKIP] 已存在独立目录: $linkPath" -ForegroundColor DarkGray
        }
    } else {
        New-Item -ItemType Junction -Path $linkPath -Target $CanonicalDir | Out-Null
        Write-Host "  [LINK] 已关联: $linkPath -> $CanonicalDir" -ForegroundColor Green
        $ManagedLinks += $linkPath
    }
}

# 4. Install isolated Python (.venv) & Node (studio/runtime/node_modules) + isolated .cache
Write-Host ""
Write-Host "-> [3/4] 在技能目录内安装隔离运行时（国内网络超时会自动切换镜像）..." -ForegroundColor Green
& $pyCmd.Source (Join-Path $CanonicalDir "studio\engine\doctor.py") --install
$docExit = $LASTEXITCODE

# 5. Write structured install manifest for exact zero-trace uninstall
Write-Host "-> [4/4] 写入安装归类清单 (.install-manifest.json)..." -ForegroundColor Green
$ManifestPath = Join-Path $CanonicalDir ".install-manifest.json"
$Manifest = [ordered]@{
    skillName    = $SkillName
    installedAt  = (Get-Date).ToString("o")
    platform     = "windows"
    installDir   = $CanonicalDir
    entryDir     = $BaseDir
    categories   = [ordered]@{
        agentLinks = $ManagedLinks
        runtimes   = @(
            (Join-Path $CanonicalDir ".venv"),
            (Join-Path $CanonicalDir "studio\runtime\node_modules")
        )
        caches     = @(
            (Join-Path $CanonicalDir ".cache"),
            (Join-Path $CanonicalDir "models"),
            (Join-Path $CanonicalDir "studio\build"),
            (Join-Path $CanonicalDir "studio\out"),
            (Join-Path $CanonicalDir "studio\engine\__pycache__"),
            (Join-Path $CanonicalDir "studio\voice\__pycache__")
        )
        skillRoot  = $CanonicalDir
    }
}
$Manifest | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $ManifestPath -Encoding UTF8

Write-Host ""
Write-Host "================================================================" -ForegroundColor Cyan
if ($docExit -eq 0) {
    Write-Host "  安装全部完成！所有代码、依赖与缓存均已隔离归类，零全局污染" -ForegroundColor Green
} else {
    Write-Host "  技能已安装，部分本机环境（如 Chrome/Node）请按上方提示补齐" -ForegroundColor Yellow
}
Write-Host "  安装目录: $CanonicalDir" -ForegroundColor Gray
Write-Host "  隔离环境: .venv (Python/ffmpeg/配音) · studio\runtime\node_modules · .cache" -ForegroundColor Gray
Write-Host "  直接体验: powershell -ExecutionPolicy Bypass -File `"$CanonicalDir\dub.ps1`" -Demo" -ForegroundColor White
Write-Host "  一键卸载: irm https://raw.githubusercontent.com/$OwnerRepo/main/uninstall.ps1 | iex" -ForegroundColor DarkYellow
Write-Host "================================================================" -ForegroundColor Cyan
