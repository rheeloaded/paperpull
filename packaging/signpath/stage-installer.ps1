# After `build_windows.py --package-only --installer --msix`. Checks the
# packages were built around the signed launcher and the installer says what
# its SignPath configuration requires, then sets the installer aside for
# SignPath under the one name the configuration accepts.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Version)
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'PaperPullSigning.psm1') -Force

$launcherSha = (Get-Content signpath-work/launcher.sha256).Trim()
Assert-SameFile -Path dist/PaperPull/PaperPull.exe -Sha256 $launcherSha
$setup = @(Get-ChildItem dist -File -Filter 'PaperPull-*-setup.exe')
if ($setup.Count -ne 1) { throw "Expected one installer, found $($setup.Count)" }
if ((Get-AuthenticodeSignature -LiteralPath $setup[0].FullName).Status -ne 'NotSigned') { throw 'The installer is signed before SignPath saw it' }
Assert-InstallerMetadata -Path $setup[0].FullName -Version $Version
New-Item -ItemType Directory -Force signpath-input/installer | Out-Null
Copy-Item -LiteralPath $setup[0].FullName -Destination signpath-input/installer/PaperPull-setup.exe -Force
Write-Output "$($setup[0].Name) carries the metadata its SignPath configuration requires, set aside for signing"
