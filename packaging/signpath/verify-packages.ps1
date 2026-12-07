# After SignPath returns the installer. Nothing is uploaded or checksummed
# before this passes.
#
# It checks the signed installer and launcher (signer, timestamp, metadata),
# that the zip and an installed copy carry the signed launcher byte for byte
# and the upstream Python exactly as the checked archive held it, that
# PaperPull starts from both and serves its providers, and then puts the
# signed installer in dist\ in place of the unsigned one, so the checksums
# taken after this are of the files that ship.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('test', 'production')][string]$Mode,
    [string]$ExpectedThumbprint = '',
    [string]$ExpectedSubject = '',
    [string]$ExpectedIssuer = '',
    [Parameter(Mandatory)][string]$Version,
    [Parameter(Mandatory)][string]$SignedInstaller,
    [Parameter(Mandatory)][string]$RunnerTemp
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
Import-Module (Join-Path $PSScriptRoot 'PaperPullSigning.psm1') -Force

function Test-Panel([string]$Launcher, [int]$Port) {
    $env:PAPERPULL_PORT = "$Port"
    $app = Start-Process -FilePath $Launcher -PassThru -WindowStyle Hidden
    try {
        $origin = "http://127.0.0.1:$Port"
        $deadline = [DateTime]::UtcNow.AddSeconds(45)
        while ([DateTime]::UtcNow -lt $deadline -and !$app.HasExited) {
            try {
                $result = Invoke-RestMethod "$origin/api/providers" -Headers @{ Origin = $origin } -TimeoutSec 2
                if ($result.providers.Count -gt 0) {
                    Write-Output "$Launcher served $($result.providers.Count) providers."
                    return
                }
            } catch {
                if ($app.HasExited) { break }
            }
            Start-Sleep -Seconds 1
        }
        throw "The PaperPull panel did not start from $Launcher"
    } finally {
        if (!$app.HasExited) { & taskkill.exe /PID $app.Id /T /F | Out-Null }
        Remove-Item Env:\PAPERPULL_PORT -ErrorAction SilentlyContinue
    }
}

$check = @{ Mode = $Mode; ExpectedThumbprint = $ExpectedThumbprint
            ExpectedSubject = $ExpectedSubject; ExpectedIssuer = $ExpectedIssuer }
$launcherSha = (Get-Content signpath-work/launcher.sha256).Trim()
$launcher = (Resolve-Path dist/PaperPull/PaperPull.exe).Path
Assert-SameFile -Path $launcher -Sha256 $launcherSha
$returned = @(Get-ChildItem -LiteralPath $SignedInstaller -Recurse -File)
if ($returned.Count -ne 1 -or $returned[0].Name -ne 'PaperPull-setup.exe') {
    throw "SignPath returned $($returned.Count) files, and only PaperPull-setup.exe was sent"
}
$setup = $returned[0].FullName
$unsigned = @(Get-ChildItem dist -File -Filter 'PaperPull-*-setup.exe')
$zip = @(Get-ChildItem dist -File -Filter 'PaperPull-*.zip')
if ($unsigned.Count -ne 1 -or $zip.Count -ne 1) { throw 'Expected exactly one installer and one portable archive in dist' }
$manifest = (Resolve-Path dist/python-files.sha256).Path

$trusted = $null
if ($Mode -eq 'test') { $trusted = & (Join-Path $PSScriptRoot 'trust-test-certificate.ps1') -Path $launcher -ExpectedThumbprint $ExpectedThumbprint }
$installedTo = Join-Path $RunnerTemp 'paperpull-installed'
$log = Join-Path $RunnerTemp 'paperpull-install.log'
try {
    foreach ($file in @($launcher, $setup)) {
        $signer = Assert-PaperPullSignature -Path $file @check
        $signer | Format-List | Out-String | Write-Output
        if ($Mode -eq 'production') {
            # The release's own update check must take this signer, or its
            # installed copies would refuse every later update.
            python packaging/signpath/updater_accepts.py $signer.Subject $signer.Issuer
            if ($LASTEXITCODE -ne 0) { throw 'The in-app update check would refuse this signature' }
        }
    }
    Assert-InstallerMetadata -Path $setup -Version $Version

    $archiveTo = Join-Path $RunnerTemp 'paperpull-portable'
    Expand-Archive -LiteralPath $zip[0].FullName -DestinationPath $archiveTo -Force
    $portable = Join-Path $archiveTo 'PaperPull'
    $install = Start-Process -FilePath $setup -ArgumentList @(
        '/VERYSILENT', '/SUPPRESSMSGBOXES', '/SP-', '/NORESTART',
        "/DIR=""$installedTo""", "/LOG=""$log"""
    ) -PassThru -Wait -WindowStyle Hidden
    if ($install.ExitCode -ne 0) {
        if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Tail 30 }
        throw "The PaperPull installer failed with exit code $($install.ExitCode)."
    }
    foreach ($directory in @($portable, $installedTo)) {
        $copy = Join-Path $directory 'PaperPull.exe'
        Assert-SameFile -Path $copy -Sha256 $launcherSha
        Assert-PaperPullSignature -Path $copy @check | Out-Null
        $count = Assert-UpstreamFiles -Root $directory -Manifest $manifest
        Write-Output "$directory carries the signed launcher and $count upstream Python files as the checked archive held them"
    }
    Test-Panel (Join-Path $portable 'PaperPull.exe') 8791
    Test-Panel (Join-Path $installedTo 'PaperPull.exe') 8792
} finally {
    if ($trusted) { $trusted.Invoke() }
}

# The signed installer takes the unsigned one's place under its release name.
$signedSha = Get-Sha256 $setup
Copy-Item -LiteralPath $setup -Destination $unsigned[0].FullName -Force
Assert-SameFile -Path $unsigned[0].FullName -Sha256 $signedSha
Write-Output "PASS. $($unsigned[0].Name) and PaperPull.exe signed and timestamped in the $Mode mode, both packages carry them."
