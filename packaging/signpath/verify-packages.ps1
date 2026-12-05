[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$ExpectedThumbprint,
    [Parameter(Mandatory)][string]$ExpectedVersion,
    [Parameter(Mandatory)][string]$RunnerTemp
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false

function Assert-Signature([string]$Path) {
    $signature = Get-AuthenticodeSignature -LiteralPath $Path
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Thumbprint -ne $ExpectedThumbprint) {
        throw "Expected a valid SignPath test signature for $Path. $($signature.StatusMessage)"
    }
    $metadata = (Get-Item -LiteralPath $Path).VersionInfo
    if ($metadata.ProductName.TrimEnd() -ne 'PaperPull' -or $metadata.ProductVersion.TrimEnd() -ne $ExpectedVersion) {
        throw "Unexpected product metadata in $Path"
    }
}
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
                    Write-Host "$Launcher served $($result.providers.Count) providers."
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

$launcher = (Get-Item dist/PaperPull/PaperPull.exe).FullName
$setup = (Get-Item signpath-output/installer/PaperPull-setup.exe).FullName
$zip = @(Get-ChildItem dist -File -Filter 'PaperPull-*.zip')
if ($zip.Count -ne 1) { throw 'Expected exactly one portable archive.' }
$cert = (Get-AuthenticodeSignature -LiteralPath $launcher).SignerCertificate
if (!$cert -or $cert.Thumbprint -ne $ExpectedThumbprint -or $cert.Subject -ne $cert.Issuer) {
    throw 'The launcher did not use the pinned self-signed SignPath test certificate.'
}

$roots = [System.Security.Cryptography.X509Certificates.X509Store]::new('Root', 'LocalMachine')
$roots.Open('ReadWrite')
$added = $false
$installedTo = Join-Path $RunnerTemp 'paperpull-trial-installed'
$log = Join-Path $RunnerTemp 'paperpull-trial-install.log'
try {
    if (!$roots.Certificates.Find('FindByThumbprint', $ExpectedThumbprint, $false).Count) {
        $roots.Add($cert)
        $added = $true
    }
    Assert-Signature $launcher
    Assert-Signature $setup
    $archiveTo = Join-Path $RunnerTemp 'paperpull-trial-portable'
    Expand-Archive -LiteralPath $zip[0].FullName -DestinationPath $archiveTo
    $portable = Join-Path $archiveTo 'PaperPull'
    $install = Start-Process -FilePath $setup -ArgumentList @(
        '/VERYSILENT', '/SUPPRESSMSGBOXES', '/SP-', '/NORESTART',
        "/DIR=""$installedTo""", "/LOG=""$log"""
    ) -PassThru -Wait -WindowStyle Hidden
    if ($install.ExitCode -ne 0) {
        if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Tail 30 }
        throw "PaperPull installer failed with exit code $($install.ExitCode)."
    }
    $launcherHash = (Get-FileHash -LiteralPath $launcher).Hash
    $manifest = Get-Content -LiteralPath dist/python-files.sha256
    foreach ($directory in @($portable, $installedTo)) {
        $copy = Join-Path $directory 'PaperPull.exe'
        Assert-Signature $copy
        if ((Get-FileHash -LiteralPath $copy).Hash -ne $launcherHash) {
            throw "The signed launcher changed in $directory"
        }
        foreach ($line in $manifest) {
            $digest, $relative = $line -split '  ', 2
            if ((Get-FileHash -LiteralPath (Join-Path $directory $relative)).Hash -ne $digest) {
                throw "An upstream runtime binary changed in $directory. File $relative"
            }
        }
    }
    Test-Panel (Join-Path $portable 'PaperPull.exe') 8791
    Test-Panel (Join-Path $installedTo 'PaperPull.exe') 8792
    Write-Host "PASS. Installer and launcher signatures verified. Both package copies preserved the signed launcher and $($manifest.Count) upstream runtime binaries."
} finally {
    if ($added) { $roots.Remove($cert) }
    $roots.Dispose()
}
