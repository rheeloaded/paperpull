# Proves the MSIX in dist installs and runs, for the Windows package
# workflow, which runs it from the checkout after building the package.
#
# The Store signs the real package. To prove this one installs, it is
# signed here with a certificate made for the job and thrown away, then
# sideloaded, listed, run for a moment and removed. Add-AppxPackage is the
# strictest manifest check there is short of the Store's own.
$ErrorActionPreference = 'Stop'
$msix = Get-ChildItem dist -Filter "PaperPull-*.msix" | Select-Object -First 1
if (-not $msix) { throw "no .msix was built" }
$publisher = ([xml](Get-Content dist/msix/AppxManifest.xml)).Package.Identity.Publisher
Write-Output "publisher in manifest: $publisher"
$cert = New-SelfSignedCertificate -Type Custom -Subject $publisher `
  -KeyUsage DigitalSignature -FriendlyName "PaperPull CI sideload" `
  -CertStoreLocation "Cert:\CurrentUser\My" `
  -TextExtension @("2.5.29.37={text}1.3.6.1.5.5.7.3.3", "2.5.29.19={text}")
$pfx = Join-Path $env:RUNNER_TEMP "sideload.pfx"
$pw = ConvertTo-SecureString -String (-join ((48..57 + 65..90) | Get-Random -Count 24 | ForEach-Object {[char]$_})) -Force -AsPlainText
Export-PfxCertificate -Cert $cert -FilePath $pfx -Password $pw | Out-Null
Import-PfxCertificate -FilePath $pfx -CertStoreLocation "Cert:\LocalMachine\Root" -Password $pw | Out-Null
$signtool = Get-ChildItem "C:\Program Files (x86)\Windows Kits\10\bin\10.*\x64\signtool.exe" | Sort-Object FullName -Descending | Select-Object -First 1
$signed = Join-Path $env:RUNNER_TEMP "sideload.msix"
Copy-Item $msix.FullName $signed
& $signtool.FullName sign /fd SHA256 /a /f $pfx /p ([System.Net.NetworkCredential]::new('', $pw).Password) $signed
Add-AppxPackage -Path $signed
$pkg = Get-AppxPackage | Where-Object { $_.Name -like "*PaperPull*" }
if (-not $pkg) { throw "the package did not install" }
Write-Output ("installed: " + $pkg.PackageFullName + " version " + $pkg.Version)
Write-Output ("install location: " + $pkg.InstallLocation)
$want = python -c "import sys; sys.path.insert(0, 'packaging'); import build_windows; print(build_windows.PY_VERSION)"
# A program inside WindowsApps starts only through the package, as
# PaperPull.exe does below, never by its path with its output read,
# so the installed interpreter is asked through its own DLL's version.
$dll = Get-ChildItem (Join-Path $pkg.InstallLocation "python") -Filter "python3*.dll" |
  Where-Object { $_.Name -ne "python3.dll" } | Select-Object -First 1
if (-not $dll) { throw "the installed package has no python3XY.dll" }
$have = "$($dll.VersionInfo.ProductVersion)".Trim()
if ($have -ne $want) { throw "the installed package carries Python $have ($($dll.Name)), and the build names $want" }
Write-Output "the installed package carries Python $have"
$env:PAPERPULL_PORT = "8790"
$proc = Start-Process -FilePath (Join-Path $pkg.InstallLocation "PaperPull.exe") -PassThru
$ok = $false
foreach ($i in 1..30) {
  Start-Sleep -Seconds 1
  try {
    $r = Invoke-WebRequest -UseBasicParsing -Headers @{Origin='http://127.0.0.1:8790'} http://127.0.0.1:8790/api/providers -TimeoutSec 2
    if ($r.StatusCode -eq 200) { $ok = $true; break }
  } catch {}
}
if (-not $ok) { throw "the panel did not answer from the installed package" }
$n = ($r.Content | ConvertFrom-Json).providers.Count
Write-Output "panel answered from the installed package with $n providers"
Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -like '*8790*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
Remove-AppxPackage -Package $pkg.PackageFullName
Remove-Item $pfx, $signed -Force
Write-Output "removed again"

