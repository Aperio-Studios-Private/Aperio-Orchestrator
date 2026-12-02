<#
.SYNOPSIS
  Aperio v2 installer for PowerShell (thin wrapper).

.DESCRIPTION
  The shared implementation is install.py; this script only finds
  Python 3 and forwards its arguments and exit code. Run with no
  switches for a plain install.
#>
[CmdletBinding()]
param(
    [string]$Prefix = $(if ($env:APERIO_PREFIX) { $env:APERIO_PREFIX } else { Join-Path $HOME ".local" }),
    [switch]$NoSkill,
    [switch]$DryRun,
    [switch]$Check,
    [switch]$Update,
    [switch]$Rollback,
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path

$python = $null
foreach ($candidate in @("python", "python3")) {
    $found = Get-Command $candidate -ErrorAction SilentlyContinue
    if ($found) { $python = $found.Source; break }
}
if (-not $python) {
    [Console]::Error.WriteLine("install.ps1: Python 3.10 or newer is required. Install Python 3, then run install.ps1 again.")
    exit 2
}

$installerArgs = @("--layout", "windows", "--prefix", $Prefix)
if ($NoSkill) { $installerArgs += "--no-skill" }
if ($DryRun) { $installerArgs += "--dry-run" }
if ($Check) { $installerArgs += "--check" }
if ($Update) { $installerArgs += "--update" }
if ($Rollback) { $installerArgs += "--rollback" }
if ($Uninstall) { $installerArgs += "--uninstall" }

& $python (Join-Path $Root "install.py") @installerArgs
exit $LASTEXITCODE
