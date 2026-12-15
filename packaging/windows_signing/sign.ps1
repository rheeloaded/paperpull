# Signs the jobs handoff.ps1 took, for the scheduled task "PaperPull Signing",
# which runs it in the signed-in session, so a SimplySign prompt shows where
# the maintainer can answer it. It goes through every job that is queued,
# signing or waiting, and ends when none is.
#
# Each file is copied from in\ to a work folder, signed there with the
# pinned certificate, checked, and only then moved to out\ with its SHA-256
# recorded. A file already in out\ whose SHA-256 is still the recorded one
# and whose signature still checks is kept, never signed a second time, so
# running a job again finishes it without signing anything twice.
#
# Before the first signature, and again after any signtool call that ran
# out of time, a probe signs a small file of its own without a timestamp.
# A probe that does not finish in a minute is most likely a SimplySign
# login waiting on screen, so the job is waiting_for_simplysign and the
# same probe is left running, for up to two hours, rather than started
# again, which would put up a second prompt. A probe that fails quickly is
# tried again each minute. A wait that runs out kills the probe and leaves
# the job waiting, marked expired, for handoff.ps1 retry.
#
# A signature that comes out wrong, or a file that no longer matches
# job.json, fails the job at once and for good. signtool gets three tries a
# file, a try that ran out of time counted as one, so a timestamp server
# that hangs while SimplySign answers fails the job rather than looping.
# Only a signtool that kept failing, or an error in this script, can be
# tried again (handoff.ps1 retry).
#
# What goes into sign.log and status.json is first stripped of this
# account's own folders and name (Protect-Text), since signtool and
# Windows name full paths in what they say, and a log may be shared.
#
# Dot-sourced, it defines its functions and signs nothing, for
# tests\test_sign_loop.ps1.

$AgentDir = $PSScriptRoot
. (Join-Path $AgentDir 'common.ps1')

$SignTimeout = 300
$ProbeTimeout = 60
$WaitLimit = 2 * 60 * 60
$PollEvery = 60
$Log = Join-Path $Root 'logs\sign.log'
New-Item -ItemType Directory -Force (Split-Path $Log) | Out-Null

# The text with this account's folders and name in it replaced by fixed
# words. The longest folder first, since the others sit inside it.
function Protect-Text([string]$text) {
  if (-not $text) { return $text }
  $folders = @(
    @($env:LOCALAPPDATA, '%LOCALAPPDATA%'), @($env:APPDATA, '%APPDATA%'), @($env:TEMP, '%TEMP%'),
    @($env:TMP, '%TMP%'), @($env:USERPROFILE, '%USERPROFILE%')
  ) | Where-Object { $_[0] } | Sort-Object { $_[0].Length } -Descending
  foreach ($f in $folders) {
    $text = [regex]::Replace($text, [regex]::Escape($f[0]), $f[1].Replace('$', '$$'), 'IgnoreCase')
    $short = $f[0] -replace '\\', '/'
    $text = [regex]::Replace($text, [regex]::Escape($short), $f[1].Replace('$', '$$'), 'IgnoreCase')
  }
  $text = [regex]::Replace($text, '(?i)[a-z]:[\\/]+(users|documents and settings)[\\/]+[^\\/\s"'']+', '%USERPROFILE%')
  # The computer's name first, since it can hold the account's.
  if ($env:COMPUTERNAME) {
    $text = [regex]::Replace($text, '(?i)(?<![a-z0-9])' + [regex]::Escape($env:COMPUTERNAME) + '(?![a-z0-9])', '%COMPUTERNAME%')
  }
  if ($env:USERNAME) {
    $text = [regex]::Replace($text, '(?i)(?<![a-z0-9])' + [regex]::Escape($env:USERNAME) + '(?![a-z0-9])', '%USERNAME%')
  }
  return $text
}

function Say([string]$text) {
  Add-Content -LiteralPath $Log -Encoding UTF8 -Value ((Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') + ' ' + (Protect-Text $text))
}

# The process and everything it started, since a CSP can start helpers.
function Stop-Tree($process) {
  & taskkill.exe /PID $process.Id /T /F 2>&1 | Out-Null
}

function Start-SignTool([string[]]$arguments, [string]$tag) {
  $out = Join-Path $Root ('logs\signtool-' + $tag + '.out')
  $err = Join-Path $Root ('logs\signtool-' + $tag + '.err')
  $quoted = @($arguments | ForEach-Object { '"' + $_ + '"' }) -join ' '
  $p = Start-Process -FilePath $SignTool -ArgumentList $quoted -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput $out -RedirectStandardError $err
  $null = $p.Handle
  return [pscustomobject]@{ Process = $p; Out = $out; Err = $err }
}

# What signtool said, read and then deleted, so only the protected words
# are kept anywhere.
function Read-Said($run) {
  $text = ''
  foreach ($f in $run.Out, $run.Err) {
    if (Test-Path -LiteralPath $f) {
      $text += (Get-Content -LiteralPath $f -Raw)
      Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue
    }
  }
  return (Protect-Text (($text -replace '\s+', ' ').Trim()))
}

# $true once the certificate's key answers. Waits as described above, and
# returns $false only when the wait ran out.
function Wait-SimplySign($status, [string]$dir) {
  $probeDir = Join-Path $Root 'probe-run'
  New-Item -ItemType Directory -Force $probeDir | Out-Null
  $started = Get-Date
  while ($true) {
    $probe = Join-Path $probeDir ('probe-' + [guid]::NewGuid().ToString('N') + '.ps1')
    Set-Content -LiteralPath $probe -Encoding ascii -Value ("'PaperPull signing probe " + (Get-Date).ToString('o') + "'")
    $run = Start-SignTool @('sign', '/sha1', $Pin.thumbprint, '/fd', 'SHA256', $probe) 'probe'
    if ($run.Process.WaitForExit($ProbeTimeout * 1000)) {
      $code = $run.Process.ExitCode
      Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue
      if ($code -eq 0) {
        $null = Read-Said $run
        if ($status.state -ceq 'waiting_for_simplysign') { Say "$($status.job_id) p$($status.phase): SimplySign answers again" }
        $status.state = 'signing'; $status.reason = ''; $status.waiting_since = ''
        Write-Status $dir $status
        return $true
      }
      $why = Read-Said $run
    } else {
      $why = 'the probe has not finished in ' + $ProbeTimeout + ' s, likely a SimplySign prompt'
      if ($status.state -cne 'waiting_for_simplysign') { Set-Waiting $status $dir $why }
      $left = $WaitLimit - ((Get-Date) - $started).TotalSeconds
      if ($left -gt 0 -and $run.Process.WaitForExit([int]($left * 1000))) {
        $code = $run.Process.ExitCode
        Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue
        if ($code -eq 0) { $null = Read-Said $run; continue }
        $why = Read-Said $run
      } else {
        Stop-Tree $run.Process
        $null = Read-Said $run
        Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue
        $status.wait_expired = $true
        Write-Status $dir $status
        Say "$($status.job_id) p$($status.phase): gave up waiting for SimplySign"
        return $false
      }
    }
    if ($status.state -cne 'waiting_for_simplysign') { Set-Waiting $status $dir $why }
    if (((Get-Date) - $started).TotalSeconds -ge $WaitLimit) {
      $status.wait_expired = $true
      Write-Status $dir $status
      Say "$($status.job_id) p$($status.phase): gave up waiting for SimplySign"
      return $false
    }
    Start-Sleep -Seconds $PollEvery
  }
}

function Set-Waiting($status, [string]$dir, [string]$why) {
  $why = Protect-Text $why
  $status.state = 'waiting_for_simplysign'
  $status.reason = $why
  $status.waiting_since = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
  Write-Status $dir $status
  Say "$($status.job_id) p$($status.phase): waiting for SimplySign, $why"
}

function Fail($status, [string]$dir, [string]$why) {
  $why = Protect-Text $why
  $status.state = 'failed:' + $why
  Write-Status $dir $status
  Say "$($status.job_id) p$($status.phase): failed, $why"
}

function Invoke-Job([string]$dir) {
  $status = Read-Status $dir
  $job = Get-Content -LiteralPath (Join-Path $dir 'job.json') -Raw | ConvertFrom-Json
  $why = Test-Job $job
  if ($why) { Fail $status $dir ('bad_job ' + $why); return }
  $status.signer = [pscustomobject][ordered]@{ thumbprint = $Pin.thumbprint; subject = $Pin.subject; issuer = $Pin.issuer }
  $work = Join-Path $dir 'work'
  $probed = $false
  foreach ($f in $job.files) {
    $in = Join-Path (Join-Path $dir 'in') $f.path
    $out = Join-Path (Join-Path $dir 'out') $f.path
    if (-not (Test-Path -LiteralPath $in) -or (Get-Sha256 $in) -cne $f.sha256) { Fail $status $dir "input_changed $($f.path)"; return }
    $kept = Test-FileRecord $status $f.path
    if ($kept -and (Test-Path -LiteralPath $out) -and (Get-Sha256 $out) -ceq $status.files.($f.path).signed_sha256 -and -not (Test-Signed $out)) {
      continue
    }
    if (Test-Path -LiteralPath $out) { Fail $status $dir "output_changed $($f.path)"; return }
    $tries = 0
    while ($true) {
      if (-not $probed) {
        if (-not (Wait-SimplySign $status $dir)) { return }
        $probed = $true
      }
      $at = Join-Path $work $f.path
      New-Item -ItemType Directory -Force (Split-Path $at) | Out-Null
      Copy-Item -LiteralPath $in -Destination $at -Force
      $run = Start-SignTool @('sign', '/sha1', $Pin.thumbprint, '/fd', 'SHA256', '/tr', $Pin.timestamp_url, '/td', 'SHA256', $at) 'file'
      if (-not $run.Process.WaitForExit($SignTimeout * 1000)) {
        Stop-Tree $run.Process
        $null = Read-Said $run
        $tries++
        Say "$($job.job_id) p$($job.phase): signtool ran past $SignTimeout s on $($f.path), stopped, try $tries"
        if ($tries -ge 3) { Fail $status $dir "signtool_timeout $($f.path) ran past $SignTimeout s three times"; return }
        $probed = $false
        continue
      }
      if ($run.Process.ExitCode -eq 0) { $null = Read-Said $run; break }
      $tries++
      $said = Read-Said $run
      Say "$($job.job_id) p$($job.phase): signtool failed on $($f.path), try $tries, $said"
      if ($tries -ge 3) { Fail $status $dir ("signtool $($f.path) " + $said); return }
      $probed = $false
      Start-Sleep -Seconds 30
    }
    $why = Test-Signed $at
    if ($why) { Fail $status $dir "bad_signature $($f.path) $why"; return }
    $sig = Get-AuthenticodeSignature -LiteralPath $at
    New-Item -ItemType Directory -Force (Split-Path $out) | Out-Null
    Move-Item -LiteralPath $at -Destination $out
    Set-FileRecord $status $f.path ([pscustomobject][ordered]@{
      sha256 = $f.sha256; signed_sha256 = (Get-Sha256 $out)
      timestamp_by = $sig.TimeStamperCertificate.Subject
    })
    $status.state = 'signing'
    Write-Status $dir $status
  }
  $status.state = 'signed'
  $status.reason = ''
  Write-Status $dir $status
  Say "$($job.job_id) p$($job.phase): signed $(@($job.files).Count) files"
}

if ($MyInvocation.InvocationName -eq '.') { return }
if (-not (Test-Path -LiteralPath $JobsDir)) { exit 0 }
$done = @{}
while ($true) {
  $next = $null
  foreach ($dir in Get-ChildItem -LiteralPath $JobsDir -Directory | ForEach-Object { Get-ChildItem -LiteralPath $_.FullName -Directory -Filter 'p*' }) {
    if ($done.ContainsKey($dir.FullName)) { continue }
    $status = Read-Status $dir.FullName
    if ($status -and ($status.state -ceq 'queued' -or $status.state -ceq 'signing' -or
        ($status.state -ceq 'waiting_for_simplysign' -and -not $status.wait_expired))) { $next = $dir.FullName; break }
  }
  if (-not $next) { break }
  $done[$next] = $true
  try { Invoke-Job $next } catch {
    $status = Read-Status $next
    Fail $status $next ('error ' + $_.Exception.Message)
  }
}
