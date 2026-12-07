# After `build_windows.py --stage-only`. Checks the staged launcher is the
# unsigned PaperPull program of this version and the upstream Python is the
# checked archive's, then names the version and the SignPath installer
# configuration for the steps after it.
#
# The version is the release's own, 0.74.0, read from VERSION. It is the
# launcher's and the installer's product version, which the in-app update
# check compares with the release, and its four-part form is their file
# version. A prerelease suffix is never signed.
[CmdletBinding()]
param([string]$Tag = '')
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'PaperPullSigning.psm1') -Force

$version = (Get-Content -LiteralPath VERSION -Raw).Trim()
if ($version -notmatch '^\d{1,4}\.\d{1,4}\.\d{1,4}$') { throw "VERSION is '$version', not a release version such as 0.74.0" }
if ($Tag -and $Tag -cne "v$version") { throw "The tag $Tag does not name VERSION's $version" }
$fileVersion = "$version.0"
$launcher = Get-Item -LiteralPath dist/PaperPull/PaperPull.exe
$info = $launcher.VersionInfo
if ($info.ProductName -cne 'PaperPull' -or $info.CompanyName -cne 'TNE Enterprises LLC' -or
    $info.ProductVersion -cne $version -or $info.FileVersion -cne $fileVersion) {
    throw "The staged launcher says it is '$($info.ProductName)' '$($info.CompanyName)' $($info.ProductVersion) $($info.FileVersion), not PaperPull $version $fileVersion"
}
if ((Get-AuthenticodeSignature -LiteralPath $launcher.FullName).Status -ne 'NotSigned') {
    throw 'The staged launcher is already signed, and only SignPath signs it'
}
$listed = @(Get-Content -LiteralPath (Join-Path $PSScriptRoot 'upstream-files.txt') | Where-Object { $_ -and -not $_.StartsWith('#') })
$recorded = @(Get-Content -LiteralPath dist/python-files.sha256 | Where-Object { $_ } | ForEach-Object { ($_ -split '  ', 2)[1] })
$differ = @(Compare-Object -ReferenceObject $listed -DifferenceObject $recorded | ForEach-Object {
    if ($_.SideIndicator -eq '<=') { "missing $($_.InputObject)" } else { "new $($_.InputObject)" } })
if ($differ) {
    throw "The interpreter's files are not the ones packaging/signpath/upstream-files.txt lists: $($differ -join ', ')"
}
$count = Assert-UpstreamFiles -Root (Resolve-Path dist/PaperPull).Path -Manifest dist/python-files.sha256
$slug = python packaging/signpath/installer_config.py slug $version
if ($LASTEXITCODE -ne 0) { throw "No installer configuration fits $version" }
Write-Output "PaperPull $version staged, launcher unsigned, $count upstream Python files as the checked archive held them, installer configuration $slug"
if ($env:GITHUB_OUTPUT) {
    "version=$version" >> $env:GITHUB_OUTPUT
    "installer-configuration=$slug" >> $env:GITHUB_OUTPUT
}
