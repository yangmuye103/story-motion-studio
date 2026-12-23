#Requires -Version 5.1
<#
.SYNOPSIS
  story-motion-studio 跨平台一键视频配音 + 字幕对齐入口（Windows）。
  自动复用仓库隔离 .venv；缺失依赖时自动补齐。

.EXAMPLE
  # 1. 一键生成带 AI 配音 + 闪避 Foley + 硬烧录字幕的示范视频
  powershell -ExecutionPolicy Bypass -File "dub.ps1" -Demo

  # 2. 给已有 MP4 视频配音并烧录字幕（纯文本 .txt 或 -Text 直传）
  powershell -ExecutionPolicy Bypass -File "dub.ps1" -Video "demo.mp4" -Script "lines.txt" -Voice 男声
  powershell -ExecutionPolicy Bypass -File "dub.ps1" -Video "demo.mp4" -Text "第一句。第二句。" -Voice 女声
#>
param(
    [switch]$Demo,
    [string]$Video = "",
    [string]$Script = "",
    [string]$Text = "",
    [string]$Voice = "男声",
    [ValidateSet("edge", "kokoro", "qwen3_tts", "openai_compat", "mock")]
    [string]$Provider = "edge",
    [string]$Bgm = "",
    [double]$BgmGainDb = -8.0,
    [switch]$NoBurnSubs,
    [switch]$MuteVideo,
    [string]$Ver = "v1"
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$Vpy  = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $Vpy)) {
    $sysPy = Get-Command python -ErrorAction SilentlyContinue
    if (-not $sysPy) { $sysPy = Get-Command py -ErrorAction SilentlyContinue }
    if (-not $sysPy) { Write-Host "[ERROR] 未检测到 Python 3.10+" -ForegroundColor Red; exit 1 }
    Write-Host "-> 首次运行，自动安装隔离依赖..." -ForegroundColor Yellow
    & $sysPy.Source (Join-Path $Root "studio\engine\doctor.py") --install
    if (-not (Test-Path -LiteralPath $Vpy)) { $Vpy = $sysPy.Source }
}

if ($Demo) {
    $demoJson = Join-Path $Root "studio\content\v3_showcase_vo.json"
    & $Vpy (Join-Path $Root "studio\engine\compose_v3.py") $demoJson --provider $Provider --voice $Voice --ver $Ver
    exit $LASTEXITCODE
}

if (-not $Script -and -not $Text) {
    Write-Host "请至少指定 -Demo、-Script <台词.txt或剧本.json> 或 -Text `"台词`"。" -ForegroundColor Red
    exit 1
}

$ArgsList = @((Join-Path $Root "studio\voice\voice_harness.py"))
if ($Script) { $ArgsList += $Script } else { $ArgsList += @("--text", $Text) }
$ArgsList += @("--provider", $Provider, "--ver", $Ver)
if ($Voice) { $ArgsList += @("--speaker", $Voice) }
if ($Video) {
    $ArgsList += @("--video", $Video, "--mode", "fit-video")
    if (-not $NoBurnSubs) { $ArgsList += "--burn-subs" }
}
if ($Bgm) {
    $ArgsList += @("--bgm", $Bgm, "--bgm-gain-db", "$BgmGainDb")
} elseif ($MuteVideo) {
    $ArgsList += "--mute-video"
}

& $Vpy @ArgsList
exit $LASTEXITCODE
