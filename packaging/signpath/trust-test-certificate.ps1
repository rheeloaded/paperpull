# The test mode only. Trusts SignPath's self-signed test certificate, taken
# from a file it signed and pinned by thumbprint, in this runner's machine
# root store, and returns the script block that removes it again. A runner
# is thrown away after its job. This is never called in the production mode,
# where only a certificate Windows already trusts is accepted.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$ExpectedThumbprint)
$ErrorActionPreference = 'Stop'
if (-not $env:GITHUB_ACTIONS) { throw 'The test certificate is trusted only on a throwaway runner' }
$cert = (Get-AuthenticodeSignature -LiteralPath $Path).SignerCertificate
if (-not $cert -or $cert.Thumbprint -ine $ExpectedThumbprint -or $cert.Subject -cne $cert.Issuer) {
    throw 'The file is not signed by the pinned self-signed SignPath test certificate'
}
$store = [System.Security.Cryptography.X509Certificates.X509Store]::new('Root', 'LocalMachine')
$store.Open('ReadWrite')
try {
    if ($store.Certificates.Find('FindByThumbprint', $cert.Thumbprint, $false).Count) { return { } }
    $store.Add($cert)
} finally { $store.Dispose() }
$thumb = $cert.Thumbprint
{
    $s = [System.Security.Cryptography.X509Certificates.X509Store]::new('Root', 'LocalMachine')
    $s.Open('ReadWrite')
    try { foreach ($c in @($s.Certificates.Find('FindByThumbprint', $thumb, $false))) { $s.Remove($c) } } finally { $s.Dispose() }
}.GetNewClosure()
