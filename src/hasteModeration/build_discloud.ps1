# Builds hasteModeration.zip for uploading to Discloud.
# Usage: powershell -ExecutionPolicy Bypass -File build_discloud.ps1
# The zip includes your .env (secrets) - never share or commit it.

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$projectRoot = Resolve-Path (Join-Path $here "..\..")
$staging = Join-Path $env:TEMP "hasteModeration_discloud"
$zip = Join-Path $projectRoot "dist\hasteModeration.zip"

if (Test-Path $staging) { Remove-Item -Recurse -Force $staging }
New-Item -ItemType Directory -Force $staging | Out-Null
New-Item -ItemType Directory -Force (Split-Path $zip) | Out-Null

Copy-Item (Join-Path $here "moderateMain.py"), (Join-Path $here "requirements.txt"), (Join-Path $here "discloud.config") $staging

$envFile = Join-Path $projectRoot ".env"
if (Test-Path $envFile) {
    Copy-Item $envFile (Join-Path $staging ".env")
} else {
    Write-Warning "No .env found at $envFile - the bot will have no token on Discloud."
}

if (Test-Path $zip) { Remove-Item -Force $zip }
# Zip the folder's contents so discloud.config sits at the root of the archive.
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($staging, $zip)
Remove-Item -Recurse -Force $staging

Write-Host "Built $zip"
