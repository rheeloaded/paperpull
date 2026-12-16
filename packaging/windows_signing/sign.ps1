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
# sign.log and status.json carry fixed words only: codes, the job's id and
# the names on its list of files. signtool's own output, which names full
# paths, is read into a code (Get-SaidCode) and deleted in a finally, and
# whatever a stopped run left of it is swept away when the task starts.
# Protect-Text drops any word that is none of those, a whitelist, so a
# message built wrongly loses words rather than leaks them.
#
# A signed file moved to out\ whose record was not written, the task
# stopped in between, is kept when its signature checks and it is the
# file in in\ signed (Test-SameProgram), rather than failing the job.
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

# Words a message may hold. Anything else is dropped.
$Vocabulary = @(
  'simplysign', 'answers', 'again', 'gave', 'up', 'waiting', 'for', 'failed', 'signtool', 'ran', 'past',
  's', 'on', 'stopped', 'try', 'signed', 'files', 'file', 'kept', 'the', 'task', 'was', 'stopped', 'before',
  'its', 'record', 'bad_job', 'input_changed', 'output_changed', 'signtool_timeout', 'bad_signature', 'error',
  'line', 'probe_timeout', 'timestamp_server', 'certificate_not_found', 'key_unavailable', 'file_in_use',
  'unrecognized', 'exit', 'not_authenticode', 'other_thumbprint', 'other_subject', 'other_issuer',
  'no_timestamp', 'other_timestamp', 'three', 'times', 'swept', 'raw', 'output', 'left', 'by', 'a', 'run'
)

function Test-Word([string]$word) {
  if (-not $word) { return $true }
  if ($Vocabulary -contains $word) { return $true }
  if ($word -cmatch '^(\d{1,20}|p(1|2|2-\d{1,20})|status_[a-z]{1,30}|[A-Z][A-Za-z]{1,60}Exception)\z') { return $true }
  if (Test-JobId $word) { return $true }
  if ($FixedFiles -ccontains $word) { return $true }
  return $word -cmatch '^PaperPull-\d{1,4}\.\d{1,4}\.\d{1,4}-setup\.exe\z'
}

# The text with every word that is not a fixed one replaced.
function Protect-Text([string]$text) {
  if (-not $text) { return $text }
  $out = foreach ($word in ($text -split ' ')) {
    $bare = $word.TrimEnd(',', ':', '.')
    if (Test-Word $bare) { $word } else { '[removed]' + $word.Substring($bare.Length) }
  }
  return ($out -join ' ')
}

function Say([string]$text) {
  Add-Content -LiteralPath $Log -Encoding UTF8 -Value ((Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') + ' ' + (Protect-Text $text))
}

# The process and everything it started, since a CSP can start helpers.
function Stop-Tree($process) {
  & taskkill.exe /PID $process.Id /T /F 2>&1 | Out-Null
}

$RawDir = Join-Path $Root 'raw'

# signtool's output goes to raw\, read into a code by Get-SaidCode and
# deleted, in a finally, by Close-SignTool.
function Start-SignTool([string[]]$arguments, [string]$tag) {
  New-Item -ItemType Directory -Force $RawDir | Out-Null
  $name = 'signtool-' + $tag + '-' + [guid]::NewGuid().ToString('N')
  $out = Join-Path $RawDir ($name + '.out')
  $err = Join-Path $RawDir ($name + '.err')
  $quoted = @($arguments | ForEach-Object { '"' + $_ + '"' }) -join ' '
  $p = Start-Process -FilePath $SignTool -ArgumentList $quoted -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput $out -RedirectStandardError $err
  $null = $p.Handle
  return [pscustomobject]@{ Process = $p; Out = $out; Err = $err }
}

# What signtool said, as a fixed code and its exit code. Its words are
# never kept.
function Get-SaidCode($run) {
  $text = ''
  foreach ($f in $run.Out, $run.Err) {
    if (Test-Path -LiteralPath $f) { $text += (Get-Content -LiteralPath $f -Raw) }
  }
  if ($text -match '(?i)timestamp') { $code = 'timestamp_server' }
  elseif ($text -match '(?i)no certificates were found') { $code = 'certificate_not_found' }
  elseif ($text -match '(?i)private key|smart ?card|keyset|\bCSP\b|provider') { $code = 'key_unavailable' }
  elseif ($text -match '(?i)being used by another process|access is denied') { $code = 'file_in_use' }
  else { $code = 'unrecognized' }
  $exit = ''
  try { if ($run.Process.HasExited) { $exit = ' exit ' + [int]$run.Process.ExitCode } } catch { }
  return $code + $exit
}

function Close-SignTool($run) {
  foreach ($f in $run.Out, $run.Err) { Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue }
}

# Whatever a run that was stopped left of signtool's output, in raw\ or,
# from agents before raw\, in logs\.
function Clear-RawOutput {
  $left = @()
  if (Test-Path -LiteralPath $RawDir) { $left += @(Get-ChildItem -LiteralPath $RawDir -File) }
  $left += @(Get-ChildItem -LiteralPath (Split-Path $Log) -File -Filter 'signtool-*')
  foreach ($f in $left) { Remove-Item -LiteralPath $f.FullName -Force -ErrorAction SilentlyContinue }
  if ($left.Count) { Say "swept $($left.Count) raw output files left by a run" }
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
    $answered = $false
    $why = ''
    try {
      if ($run.Process.WaitForExit($ProbeTimeout * 1000)) {
        if ($run.Process.ExitCode -eq 0) { $answered = $true } else { $why = Get-SaidCode $run }
      } else {
        if ($status.state -cne 'waiting_for_simplysign') { Set-Waiting $status $dir 'probe_timeout' }
        $left = $WaitLimit - ((Get-Date) - $started).TotalSeconds
        if ($left -gt 0 -and $run.Process.WaitForExit([int]($left * 1000))) {
          # The prompt was answered. The next probe, a moment later, says
          # whether the key works now.
          if ($run.Process.ExitCode -eq 0) { continue }
          $why = Get-SaidCode $run
        } else {
          Stop-Tree $run.Process
          $status.wait_expired = $true
          Write-Status $dir $status
          Say "$($status.job_id) p$($status.phase): gave up waiting for SimplySign"
          return $false
        }
      }
    } finally {
      Close-SignTool $run
      Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue
    }
    if ($answered) {
      if ($status.state -ceq 'waiting_for_simplysign') { Say "$($status.job_id) p$($status.phase): SimplySign answers again" }
      $status.state = 'signing'; $status.reason = ''; $status.waiting_since = ''
      Write-Status $dir $status
      return $true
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

function Add-Signed($status, [string]$dir, $f, [string]$out) {
  $sig = Get-AuthenticodeSignature -LiteralPath $out
  Set-FileRecord $status $f.path ([pscustomobject][ordered]@{
    sha256 = $f.sha256; signed_sha256 = (Get-Sha256 $out)
    # A fixed word, not the certificate's own subject. Test-Signed has held
    # the timestamp's signer to the pin before a file is recorded.
    timestamp_by = 'certum_timestamp'
  })
  $status.state = 'signing'
  Write-Status $dir $status
}

function Invoke-Job([string]$dir) {
  $status = Read-Status $dir
  $job = Get-Content -LiteralPath (Join-Path $dir 'job.json') -Raw | ConvertFrom-Json
  if (Test-Job $job) { Fail $status $dir 'bad_job'; return }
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
    if (-not $kept -and (Test-Path -LiteralPath $out) -and -not (Test-Signed $out) -and (Test-SameProgram $in $out)) {
      # Moved to out\ and then the task stopped, before its record.
      Add-Signed $status $dir $f $out
      Say "$($job.job_id) p$($job.phase): kept signed $($f.path), the task stopped before its record"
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
      $outcome = ''
      $said = ''
      try {
        if (-not $run.Process.WaitForExit($SignTimeout * 1000)) {
          Stop-Tree $run.Process
          $outcome = 'timeout'
        } elseif ($run.Process.ExitCode -eq 0) {
          $outcome = 'signed'
        } else {
          $outcome = 'failed'
          $said = Get-SaidCode $run
        }
      } finally {
        Close-SignTool $run
      }
      if ($outcome -ceq 'signed') { break }
      $tries++
      if ($outcome -ceq 'timeout') {
        Say "$($job.job_id) p$($job.phase): signtool ran past $SignTimeout s on $($f.path), stopped, try $tries"
        if ($tries -ge 3) { Fail $status $dir "signtool_timeout $($f.path) three times"; return }
        $probed = $false
        continue
      }
      Say "$($job.job_id) p$($job.phase): signtool failed on $($f.path), try $tries, $said"
      if ($tries -ge 3) { Fail $status $dir "signtool $($f.path) $said"; return }
      $probed = $false
      Start-Sleep -Seconds 30
    }
    $why = Test-Signed $at
    if ($why) { Fail $status $dir "bad_signature $($f.path) $why"; return }
    New-Item -ItemType Directory -Force (Split-Path $out) | Out-Null
    Move-Item -LiteralPath $at -Destination $out
    Add-Signed $status $dir $f $out
  }
  $status.state = 'signed'
  $status.reason = ''
  Write-Status $dir $status
  Say "$($job.job_id) p$($job.phase): signed $(@($job.files).Count) files"
}

if ($MyInvocation.InvocationName -eq '.') { return }
Clear-RawOutput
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
    Fail $status $next ('error ' + $_.Exception.GetType().Name + ' line ' + $_.InvocationInfo.ScriptLineNumber)
  }
}
