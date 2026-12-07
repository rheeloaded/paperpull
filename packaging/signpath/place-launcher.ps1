# After SignPath returns PaperPull.exe. Checks its signature, puts it in the
# stage so the zip, MSIX and installer are all built around it, and records
# its SHA-256 for the checks at the end.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Signed,
    [Parameter(Mandatory)][ValidateSet('test', 'production')][string]$Mode,
    [string]$ExpectedThumbprint = '',
    [string]$ExpectedSubject = '',
    [string]$ExpectedIssuer = '',
    [Parameter(Mandatory)][string]$Version
)
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'PaperPullSigning.psm1') -Force

$files = @(Get-ChildItem -LiteralPath $Signed -Recurse -File)
if ($files.Count -ne 1 -or $files[0].Name -ne 'PaperPull.exe') {
    throw "SignPath returned $($files.Count) files, and only PaperPull.exe was sent"
}
$launcher = $files[0].FullName
$trusted = $null
if ($Mode -eq 'test') { $trusted = & (Join-Path $PSScriptRoot 'trust-test-certificate.ps1') -Path $launcher -ExpectedThumbprint $ExpectedThumbprint }
try {
    Assert-PaperPullSignature -Path $launcher -Mode $Mode -ExpectedThumbprint $ExpectedThumbprint `
        -ExpectedSubject $ExpectedSubject -ExpectedIssuer $ExpectedIssuer | Format-List | Out-String | Write-Output
} finally {
    if ($trusted) { $trusted.Invoke() }
}
$info = (Get-Item -LiteralPath $launcher).VersionInfo
if ($info.ProductName -cne 'PaperPull' -or $info.CompanyName -cne 'TNE Enterprises LLC' -or
    $info.ProductVersion -cne $Version -or $info.FileVersion -cne "$Version.0") {
    throw 'The signed launcher does not say it is this version of PaperPull'
}
Copy-Item -LiteralPath $launcher -Destination dist/PaperPull/PaperPull.exe -Force
New-Item -ItemType Directory -Force signpath-work | Out-Null
Get-Sha256 dist/PaperPull/PaperPull.exe | Set-Content -Encoding ascii signpath-work/launcher.sha256
Write-Output "The signed launcher is in the stage, SHA-256 $(Get-Content signpath-work/launcher.sha256)"
