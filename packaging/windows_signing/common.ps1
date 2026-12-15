# What the signing PC's two scripts share, handoff.ps1, which tools/windows_sign.py
# runs over SSH, and sign.ps1, which the scheduled task runs in the signed-in
# session. Windows PowerShell 5.1, so nothing newer than it is used. Read
# with dot-sourcing, after $AgentDir is set.
#
# A job is a folder under jobs\<job id>\p<phase>, holding job.json as the
# orchestrator sent it, in\ with the files to sign, out\ with the signed
# ones and status.json. The job id is <mode>-<version>-<stage run id>-<first
# 12 of the commit>, the mode release or rehearsal, so a job folder can only
# ever hold one build's files and a rehearsal's never meets a release's, and
# a job.json that is not exactly the one already there is refused. Phase 1
# is p1. Phase 2 is p2-<package run id>, so each package run's installer is
# its own job.

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

$Root = Join-Path $env:LOCALAPPDATA 'PaperPull-Signing'
$JobsDir = Join-Path $Root 'jobs'
$SignTool = Join-Path $Root 'sdk\bin\10.0.28000.0\x64\signtool.exe'
$Pin = Get-Content -LiteralPath (Join-Path $AgentDir 'signer.json') -Raw | ConvertFrom-Json
$FixedFiles = @(Get-Content -LiteralPath (Join-Path $AgentDir 'files.txt') | Where-Object { $_ })

$JobKeys = @('kind', 'job_id', 'mode', 'version', 'commit', 'run_id', 'phase', 'files')
$JobKeysPhase2 = @('package_run')

function Test-Integer($value) {
  return ($value -is [int] -or $value -is [long]) -and $value -ge 0
}

# Why job.json may not be signed, or $null when it may. Everything in it is
# checked, and anything it holds that is not asked for is a reason too.
function Test-Job($job) {
  if ($null -eq $job -or $job -isnot [System.Management.Automation.PSCustomObject]) { return 'job.json is not an object' }
  $names = @($job.PSObject.Properties | ForEach-Object { $_.Name })
  $allowed = $JobKeys
  if ($names -contains 'phase' -and $job.phase -is [int] -and $job.phase -eq 2) { $allowed = $JobKeys + $JobKeysPhase2 }
  foreach ($n in $names) { if ($allowed -cnotcontains $n) { return "job.json holds $n, which a job does not" } }
  foreach ($n in $allowed) { if ($names -cnotcontains $n) { return "job.json has no $n" } }
  if ($job.kind -cne 'paperpull-signing-job') { return 'job.json is not a signing job' }
  if ($job.mode -isnot [string] -or $job.mode -cnotmatch '^(release|rehearsal)\z') { return 'the mode is not release or rehearsal' }
  if ($job.version -isnot [string] -or $job.version -cnotmatch '^\d{1,4}\.\d{1,4}\.\d{1,4}\z') { return 'the version is not N.N.N' }
  if ($job.commit -isnot [string] -or $job.commit -cnotmatch '^[0-9a-f]{40}\z') { return 'the commit is not 40 hex digits' }
  if (-not (Test-Integer $job.run_id) -or "$($job.run_id)" -cnotmatch '^\d{1,20}\z') { return 'the run id is not a number' }
  if (-not ($job.phase -is [int] -and ($job.phase -eq 1 -or $job.phase -eq 2))) { return 'the phase is not 1 or 2' }
  $id = '{0}-{1}-{2}-{3}' -f $job.mode, $job.version, $job.run_id, $job.commit.Substring(0, 12)
  if ($job.job_id -isnot [string] -or $job.job_id -cne $id) { return "the job id is not $id" }
  if ($job.phase -eq 2 -and (-not (Test-Integer $job.package_run) -or "$($job.package_run)" -cnotmatch '^\d{1,20}\z')) { return 'the package run id is not a number' }
  if ($job.files -isnot [array]) { return 'files is not a list' }
  if ($job.phase -eq 1) { $want = $FixedFiles } else { $want = @("PaperPull-$($job.version)-setup.exe") }
  if ($job.files.Count -ne $want.Count) { return "files lists $($job.files.Count), not $($want.Count)" }
  for ($i = 0; $i -lt $want.Count; $i++) {
    $f = $job.files[$i]
    if ($f -isnot [System.Management.Automation.PSCustomObject]) { return "file $i is not an object" }
    $fn = @($f.PSObject.Properties | ForEach-Object { $_.Name })
    if ($fn.Count -ne 2 -or $fn -cnotcontains 'path' -or $fn -cnotcontains 'sha256') { return "file $i is not a path and a sha256" }
    if ($f.path -isnot [string] -or $f.path -cne $want[$i]) { return "file $i is not $($want[$i])" }
    if ($f.sha256 -isnot [string] -or $f.sha256 -cnotmatch '^[0-9a-f]{64}\z') { return "the sha256 of $($f.path) is not 64 hex digits" }
  }
  return $null
}

function Test-JobId([string]$id) {
  return $id -cmatch '^(release|rehearsal)-\d{1,4}\.\d{1,4}\.\d{1,4}-\d{1,20}-[0-9a-f]{12}\z'
}

# 1, or 2-<package run id>, as the orchestrator names a phase.
function Test-PhaseWord([string]$phase) {
  return $phase -cmatch '^(1|2-\d{1,20})\z'
}

function Get-PhaseWord($job) {
  if ($job.phase -eq 1) { return '1' }
  return '2-' + $job.package_run
}

function Get-Sha256([string]$path) {
  return (Get-FileHash -Algorithm SHA256 -LiteralPath $path).Hash.ToLowerInvariant()
}

function Get-PhaseDir([string]$id, [string]$phase) {
  return Join-Path (Join-Path $JobsDir $id) ('p' + $phase)
}

# Why the signature on a file is not the pinned certificate's, valid and
# timestamped, or $null when it is.
function Test-Signed([string]$path) {
  $sig = Get-AuthenticodeSignature -LiteralPath $path
  $cert = $sig.SignerCertificate
  if ([string]$sig.Status -cne 'Valid') { return "not validly signed: $($sig.Status) $($sig.StatusMessage)" }
  if ([string]$sig.SignatureType -cne 'Authenticode') { return "a $($sig.SignatureType) signature" }
  if ($cert.Thumbprint -cne $Pin.thumbprint) { return "signed by certificate $($cert.Thumbprint)" }
  if ($cert.Subject -cne $Pin.subject) { return "signed by $($cert.Subject)" }
  if ($cert.Issuer -cne $Pin.issuer) { return "its certificate is from $($cert.Issuer)" }
  if (-not $sig.TimeStamperCertificate) { return 'no timestamp' }
  return $null
}

function Read-Status([string]$dir) {
  $at = Join-Path $dir 'status.json'
  if (-not (Test-Path -LiteralPath $at)) { return $null }
  return Get-Content -LiteralPath $at -Raw | ConvertFrom-Json
}

# Whole or not at all, so a reader never sees half a file.
function Write-Status([string]$dir, $status) {
  $status.updated = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
  $tmp = Join-Path $dir ('status.' + [guid]::NewGuid().ToString('N') + '.tmp')
  [IO.File]::WriteAllText($tmp, ($status | ConvertTo-Json -Depth 6), (New-Object Text.UTF8Encoding($false)))
  Move-Item -LiteralPath $tmp -Destination (Join-Path $dir 'status.json') -Force
}

function New-Status($job) {
  return [pscustomobject][ordered]@{
    job_id = $job.job_id; phase = $job.phase; state = 'queued'; reason = ''
    updated = ''; waiting_since = ''; wait_expired = $false
    signer = $null; files = [pscustomobject]@{}
  }
}

function Test-FileRecord($status, [string]$rel) {
  return @($status.files.PSObject.Properties | Where-Object { $_.Name -ceq $rel }).Count -gt 0
}

function Set-FileRecord($status, [string]$rel, $record) {
  if (Test-FileRecord $status $rel) { $status.files.$rel = $record }
  else { $status.files | Add-Member -NotePropertyName $rel -NotePropertyValue $record }
}
