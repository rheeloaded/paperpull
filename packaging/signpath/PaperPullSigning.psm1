# Checks shared by the SignPath test workflow and the Windows package
# workflow. Each function throws with one line saying what is wrong, so a
# step that calls it stops there.
#
# Two modes, never mixed. "test" expects SignPath's self-signed test
# certificate, pinned by its thumbprint, and is only ever trusted for the
# length of one check on a throwaway runner. "production" expects the
# SignPath Foundation certificate by its exact subject and issuer, trusted
# by Windows itself, and refuses a self-signed one outright.

Set-StrictMode -Version 3
$ErrorActionPreference = 'Stop'

function Assert-PaperPullSignature {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][ValidateSet('test', 'production')][string]$Mode,
        [string]$ExpectedThumbprint = '',
        [string]$ExpectedSubject = '',
        [string]$ExpectedIssuer = ''
    )
    Test-PaperPullSignature -Signature (Get-AuthenticodeSignature -LiteralPath $Path) -Path $Path -Mode $Mode `
        -ExpectedThumbprint $ExpectedThumbprint -ExpectedSubject $ExpectedSubject -ExpectedIssuer $ExpectedIssuer
}

# The rules, on a signature already read, so a test can hand it one that
# Windows would never produce on this machine, such as one with no timestamp.
function Test-PaperPullSignature {
    param(
        [Parameter(Mandatory)]$Signature,
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][ValidateSet('test', 'production')][string]$Mode,
        [string]$ExpectedThumbprint = '',
        [string]$ExpectedSubject = '',
        [string]$ExpectedIssuer = ''
    )
    $sig = $Signature
    if ($sig.Status -ne 'Valid') {
        throw "$Path is not validly signed. Status $($sig.Status). $($sig.StatusMessage)"
    }
    $cert = $sig.SignerCertificate
    if (-not $cert) { throw "$Path has no signer certificate" }
    if (-not $sig.TimeStamperCertificate) {
        throw "$Path is signed without a timestamp, so its signature would end with the certificate"
    }
    if ($Mode -eq 'test') {
        if ($ExpectedThumbprint -notmatch '^[0-9A-Fa-f]{40}$') { throw 'The test mode needs the pinned test thumbprint' }
        if ($cert.Thumbprint -ine $ExpectedThumbprint) {
            throw "$Path is signed by $($cert.Thumbprint), not the pinned SignPath test certificate"
        }
        if ($cert.Subject -cne $cert.Issuer) {
            throw "$Path carries a certificate that is not self-signed, and the test mode expects only the test certificate"
        }
    } else {
        if (-not $ExpectedSubject -or -not $ExpectedIssuer) {
            throw 'The production mode needs the expected subject and issuer'
        }
        if ($cert.Subject -ceq $cert.Issuer) {
            throw "$Path carries a self-signed certificate, which never signs a release"
        }
        if ($cert.Subject -cne $ExpectedSubject) {
            throw "$Path is signed by '$($cert.Subject)', not '$ExpectedSubject'"
        }
        if ($cert.Issuer -cne $ExpectedIssuer) {
            throw "$Path carries a certificate issued by '$($cert.Issuer)', not '$ExpectedIssuer'"
        }
    }
    [pscustomobject]@{
        Path = $Path
        Subject = $cert.Subject
        Issuer = $cert.Issuer
        Thumbprint = $cert.Thumbprint
        TimeStamper = $sig.TimeStamperCertificate.Subject
    }
}

function Get-Sha256([string]$Path) {
    (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant()
}

# The upstream Python's programs and libraries in a copy of the package must
# be exactly the ones the checked python-build-standalone archive held, byte
# for byte: none changed, none missing and none added. They are never signed
# by this project.
function Assert-UpstreamFiles {
    param(
        [Parameter(Mandatory)][string]$Root,
        [Parameter(Mandatory)][string]$Manifest
    )
    $want = @{}
    foreach ($line in Get-Content -LiteralPath $Manifest) {
        if (-not $line) { continue }
        $parts = $line -split '  ', 2
        if ($parts.Count -ne 2 -or $parts[0] -notmatch '^[0-9a-f]{64}$') { throw "Unreadable line in $Manifest" }
        $want[$parts[1]] = $parts[0]
    }
    if ($want.Count -eq 0) { throw "$Manifest lists no file" }
    $python = Join-Path $Root 'python'
    $found = @(foreach ($dir in @($python, (Join-Path $python 'DLLs'))) {
        if (Test-Path -LiteralPath $dir) {
            Get-ChildItem -LiteralPath $dir -File |
                Where-Object { $_.Extension -in '.exe', '.dll', '.pyd' } |
                ForEach-Object { $_.FullName.Substring($Root.TrimEnd('\').Length + 1) }
        }
    })
    $extra = @($found | Where-Object { -not $want.ContainsKey($_) })
    if ($extra) { throw "Not from the checked archive, in ${Root}: $($extra -join ', ')" }
    foreach ($rel in $want.Keys) {
        $at = Join-Path $Root $rel
        if (-not (Test-Path -LiteralPath $at -PathType Leaf)) { throw "Missing from ${Root}: $rel" }
        if ((Get-Sha256 $at) -ne $want[$rel]) { throw "Changed since the checked archive, in ${Root}: $rel" }
    }
    $want.Count
}

# The launcher copy must be the one SignPath signed, byte for byte.
function Assert-SameFile {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Sha256)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { throw "Missing $Path" }
    if ((Get-Sha256 $Path) -ne $Sha256.ToLowerInvariant()) { throw "$Path is not the file that was signed" }
}

# The strings the installer says it is, against what the SignPath
# configuration for its version length requires, padding included.
function Assert-InstallerMetadata {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Version)
    $json = python packaging/signpath/installer_config.py expect $Version
    if ($LASTEXITCODE -ne 0) { throw "No installer configuration fits $Version" }
    $want = $json | ConvertFrom-Json
    $have = (Get-Item -LiteralPath $Path).VersionInfo
    foreach ($field in 'ProductName', 'CompanyName', 'ProductVersion', 'FileVersion') {
        if ($have.$field -cne $want.$field) {
            throw ("{0} of {1} is '{2}' ({3} characters), and the SignPath configuration expects '{4}' ({5})" -f
                $field, $Path, $have.$field, "$($have.$field)".Length, $want.$field, $want.$field.Length)
        }
    }
}

Export-ModuleMember -Function Assert-PaperPullSignature, Test-PaperPullSignature, Assert-UpstreamFiles, Assert-SameFile,
    Assert-InstallerMetadata, Get-Sha256
