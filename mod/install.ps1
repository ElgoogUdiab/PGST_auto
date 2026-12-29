[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$GameRoot = $env:PGST_GAME_ROOT,
    [string]$Archive,
    [switch]$CheckOnly
)

$ErrorActionPreference = "Stop"
$game = "PUKEY_GODDESS_SHOT_TRICK"
$source = Join-Path $PSScriptRoot "PGST"
$script = Join-Path $source "Scripts\main.lua"
$expectedLua = "1cc9504dfb9ac74030def2f4361f51bbfc5f7491f00e713a7678e7377f9ec3f8"
$expectedArchive = "251ad0d1381a241750e036f5918cbf2b5d7ec58ebc608cb2dd09d459d0c81e45"

function Confirm-PgstFileHash([string]$Path, [string]$Expected) {
    $digest = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
    if ($digest -ne $Expected) { throw "SHA256 mismatch for $Path" }
    Write-Output "OK $digest $Path"
}

Confirm-PgstFileHash $script $expectedLua
if ($Archive) { Confirm-PgstFileHash $Archive $expectedArchive }
if ($CheckOnly) { return }
if (-not $GameRoot -or -not $Archive) { throw "Supply -GameRoot and -Archive for a fresh installation." }

$bin = Join-Path (Resolve-Path -LiteralPath $GameRoot).Path "$game\Binaries\Win64"
$exe = Join-Path $bin "$game-Win64-Shipping.exe"
$loader = Join-Path $bin "ue4ss"
$proxy = Join-Path $bin "dwmapi.dll"
if ((Get-Item -LiteralPath $exe).VersionInfo.FileVersion -ne "1.0.2.3104") {
    throw "Unsupported PGST version. Expected 1.0.2.3104."
}
if (Get-Process -Name "$game-Win64-Shipping" -ErrorAction SilentlyContinue) {
    throw "Exit PGST before installing."
}
if ((Test-Path -LiteralPath $loader) -or (Test-Path -LiteralPath $proxy)) {
    throw "Existing loader detected. No files replaced."
}
if (-not $PSCmdlet.ShouldProcess($bin, "Install pinned UE4SS and PGST v6")) { return }

# Extract in a separate local directory. Activate only after all files are ready.
$staging = Join-Path $PSScriptRoot "..\local"
$stage = Join-Path $staging ("loader-" + [guid]::NewGuid().ToString("N"))
Expand-Archive -LiteralPath $Archive -DestinationPath $stage
New-Item -ItemType Directory -Path $loader | Out-Null
New-Item -ItemType Directory -Path "$loader\Mods" | Out-Null
foreach ($item in "UE4SS.dll","UE4SS_SDK_Backends","LICENSE","UE4SS-settings.ini","Mods\shared") {
    Copy-Item -LiteralPath "$stage\ue4ss\$item" -Destination "$loader\$item" -Recurse
}
Copy-Item -LiteralPath $source -Destination "$loader\Mods\PGST" -Recurse
Set-Content -LiteralPath "$loader\Mods\mods.txt" -Value "PGST : 1" -Encoding ascii
Confirm-PgstFileHash "$loader\Mods\PGST\Scripts\main.lua" $expectedLua
New-Item -ItemType Directory -Force -Path "$env:LOCALAPPDATA\PGST_MCP" | Out-Null
[System.IO.File]::Copy("$stage\dwmapi.dll", $proxy, $false)
Write-Output "PGST v6 installed. Staging files remain in $stage"
