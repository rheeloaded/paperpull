# The one way in to the signing PC, for tools/windows_sign.py over SSH,
# through handoff.cmd, which stores standard input in a file first and names
# it with -StdinFile.
#
# The phase is 1, or 2-<package run id> (common.ps1).
#
#     handoff.ps1 submit <job id> <phase>   a job archive, base64, on standard input
#     handoff.ps1 status <job id> <phase>
#     handoff.ps1 fetch <job id> <phase>    the signed files, base64, on standard output
#     handoff.ps1 retry <job id> <phase>    again after signtool or the script failed, or a wait ran out
#     handoff.ps1 start <job id> <phase>    the task again, for a job still to finish
#     handoff.ps1 version                   the installed agent's files and their SHA-256
#
# Each answers with one line of JSON, or for fetch the archive, and a refusal
# is {"error": ...} with exit code 2. It signs nothing itself. A job it takes
# is checked whole, every file against job.json, and handed to the scheduled
# task "PaperPull Signing", which signs in the signed-in session where any
# SimplySign prompt can be answered.
#
# Run as an SSH key's forced command, it is given no arguments and reads them
# from SSH_ORIGINAL_COMMAND, the command the orchestrator asked for, so the
# key can run this and nothing else.
param([string]$Verb = '', [string]$Id = '', [string]$Phase = '', [string]$StdinFile = '')

$AgentDir = $PSScriptRoot
. (Join-Path $AgentDir 'common.ps1')
$TaskName = 'PaperPull Signing'
$MaxArchive = 256MB

function Answer($object, [int]$code = 0) {
  [Console]::Out.WriteLine(($object | ConvertTo-Json -Depth 6 -Compress))
  exit $code
}

function Refuse([string]$why) { Answer ([ordered]@{ error = $why }) 2 }

if (-not $Verb -and $env:SSH_ORIGINAL_COMMAND) {
  $asked = $env:SSH_ORIGINAL_COMMAND -replace '^.*handoff\.(cmd|ps1)"?\s*', ''
  $words = @($asked.Trim() -split '\s+' | Where-Object { $_ })
  if ($words.Count -gt 3) { Refuse 'too many words in the command' }
  if ($words.Count -gt 0) { $Verb = $words[0] }
  if ($words.Count -gt 1) { $Id = $words[1] }
  if ($words.Count -gt 2) { $Phase = $words[2] }
}

if ($Verb -cnotmatch '^(submit|status|fetch|retry|start|version)\z') { Refuse "no such verb: $Verb" }
if ($Verb -ne 'version') {
  if (-not (Test-JobId $Id)) { Refuse 'not a job id' }
  if (-not (Test-PhaseWord $Phase)) { Refuse 'the phase is not 1 or 2-<package run>' }
  $PhaseNo = [int]$Phase.Substring(0, 1)
  $Dir = Get-PhaseDir $Id $Phase
}

function Start-Signing {
  try {
    Start-ScheduledTask -TaskName $TaskName
    return 'started'
  } catch {
    return ('not started: ' + $_.Exception.Message)
  }
}

function Get-Answer([string]$task) {
  $status = Read-Status $Dir
  if (-not $status) { return [ordered]@{ state = 'absent' } }
  $out = [ordered]@{}
  foreach ($p in $status.PSObject.Properties) { $out[$p.Name] = $p.Value }
  try { $out['task'] = [string](Get-ScheduledTask -TaskName $TaskName).State } catch { $out['task'] = 'missing' }
  if ($task) { $out['started'] = $task }
  return $out
}

function Test-Live($status) {
  return $status -and ($status.state -ceq 'queued' -or $status.state -ceq 'signing' -or
    ($status.state -ceq 'waiting_for_simplysign' -and -not $status.wait_expired))
}

switch ($Verb) {
  'version' {
    $files = [ordered]@{}
    foreach ($f in Get-ChildItem -LiteralPath $AgentDir -File | Sort-Object Name) { $files[$f.Name] = Get-Sha256 $f.FullName }
    $task = 'missing'
    try { $task = [string](Get-ScheduledTask -TaskName $TaskName).State } catch { }
    Answer ([ordered]@{ agent = $files; task = $task; signtool = (Test-Path -LiteralPath $SignTool) })
  }

  'status' { Answer (Get-Answer '') }

  'start' {
    $status = Read-Status $Dir
    if (-not (Test-Live $status)) { Refuse 'the job is not one still to finish' }
    Answer (Get-Answer (Start-Signing))
  }

  'retry' {
    $status = Read-Status $Dir
    if (-not $status) { Refuse 'no such job' }
    $again = ($status.state -like 'failed:signtool*') -or ($status.state -like 'failed:error*') -or
      ($status.state -ceq 'waiting_for_simplysign' -and $status.wait_expired)
    if (-not $again) { Refuse "the job is $($status.state), which is not tried again" }
    $status.state = 'queued'
    $status.reason = ''
    $status.wait_expired = $false
    $status.waiting_since = ''
    Write-Status $Dir $status
    Answer (Get-Answer (Start-Signing))
  }

  'fetch' {
    $status = Read-Status $Dir
    if (-not $status -or $status.state -cne 'signed') { Refuse 'the job is not signed' }
    $job = Get-Content -LiteralPath (Join-Path $Dir 'job.json') -Raw | ConvertFrom-Json
    Add-Type -AssemblyName System.IO.Compression
    $mem = New-Object IO.MemoryStream
    $zip = New-Object IO.Compression.ZipArchive($mem, [IO.Compression.ZipArchiveMode]::Create, $true)
    foreach ($f in $job.files) {
      $at = Join-Path (Join-Path $Dir 'out') $f.path
      $why = Test-Signed $at
      if ($why) { Refuse "$($f.path) is $why" }
      if ((Get-Sha256 $at) -cne $status.files.($f.path).signed_sha256) { Refuse "$($f.path) changed after it was signed" }
      $entry = $zip.CreateEntry('files/' + $f.path.Replace('\', '/'), [IO.Compression.CompressionLevel]::Optimal)
      $w = $entry.Open()
      $bytes = [IO.File]::ReadAllBytes($at)
      $w.Write($bytes, 0, $bytes.Length)
      $w.Dispose()
    }
    foreach ($name in 'status.json', 'job.json') {
      $entry = $zip.CreateEntry($name)
      $w = $entry.Open()
      $bytes = [IO.File]::ReadAllBytes((Join-Path $Dir $name))
      $w.Write($bytes, 0, $bytes.Length)
      $w.Dispose()
    }
    $zip.Dispose()
    [Console]::Out.Write([Convert]::ToBase64String($mem.ToArray()))
    exit 0
  }

  'submit' {
    $inbox = Join-Path $Root 'inbox'
    if (-not $StdinFile -or (Split-Path -Parent $StdinFile) -ne $inbox -or -not (Test-Path -LiteralPath $StdinFile)) {
      Refuse 'no standard input came through handoff.cmd'
    }
    $text = [IO.File]::ReadAllText($StdinFile)
    if ($text.Length -gt ($MaxArchive / 3 * 4 + 16)) { Refuse 'the archive is too large' }
    try { $bytes = [Convert]::FromBase64String($text.Trim()) } catch { Refuse 'the archive is not base64' }
    Add-Type -AssemblyName System.IO.Compression
    try {
      $zip = New-Object IO.Compression.ZipArchive((New-Object IO.MemoryStream(, $bytes)), [IO.Compression.ZipArchiveMode]::Read)
    } catch { Refuse 'the archive is not a zip' }
    $entries = @{}
    foreach ($e in $zip.Entries) {
      if ($entries.ContainsKey($e.FullName)) { Refuse "the archive holds $($e.FullName) twice" }
      $entries[$e.FullName] = $e
    }
    if (-not $entries.ContainsKey('job.json')) { Refuse 'the archive holds no job.json' }
    $r = New-Object IO.MemoryStream
    $s = $entries['job.json'].Open(); $s.CopyTo($r); $s.Dispose()
    $jobBytes = $r.ToArray()
    try { $job = [Text.Encoding]::UTF8.GetString($jobBytes) | ConvertFrom-Json } catch { Refuse 'job.json is not JSON' }
    $why = Test-Job $job
    if ($why) { Refuse $why }
    if ($job.job_id -cne $Id -or (Get-PhaseWord $job) -cne $Phase) { Refuse 'job.json is for another job or phase' }
    $want = @('job.json') + @($job.files | ForEach-Object { 'files/' + $_.path.Replace('\', '/') })
    if ($entries.Count -ne $want.Count) { Refuse "the archive holds $($entries.Count) entries, not $($want.Count)" }
    foreach ($w in $want) { if (-not $entries.ContainsKey($w)) { Refuse "the archive holds no $w" } }

    $sha = [Security.Cryptography.SHA256]::Create()
    $jobHash = -join ($sha.ComputeHash($jobBytes) | ForEach-Object { $_.ToString('x2') })
    if (Test-Path -LiteralPath $Dir) {
      # The same job again resumes it. Anything else under its id is refused,
      # so one job's folder never holds another build's files.
      $there = Get-Sha256 (Join-Path $Dir 'job.json')
      if ($there -cne $jobHash) { Refuse "a different job.json is already here as $Id phase $Phase" }
      $status = Read-Status $Dir
      $task = ''
      if (Test-Live $status) { $task = Start-Signing }
      Answer (Get-Answer $task)
    }
    if ($PhaseNo -eq 2) {
      $first = Read-Status (Get-PhaseDir $Id '1')
      if (-not $first -or $first.state -cne 'signed') { Refuse 'phase 1 of this job is not signed' }
    }

    $jobDir = Join-Path $JobsDir $Id
    New-Item -ItemType Directory -Force $jobDir | Out-Null
    $tmp = Join-Path $jobDir ('.incoming-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory $tmp | Out-Null
    try {
      foreach ($f in $job.files) {
        $to = Join-Path (Join-Path $tmp 'in') $f.path
        New-Item -ItemType Directory -Force (Split-Path $to) | Out-Null
        $s = $entries['files/' + $f.path.Replace('\', '/')].Open()
        $o = [IO.File]::Create($to)
        $s.CopyTo($o); $o.Dispose(); $s.Dispose()
        if ((Get-Sha256 $to) -cne $f.sha256) { Refuse "$($f.path) is not the file job.json names" }
      }
      [IO.File]::WriteAllBytes((Join-Path $tmp 'job.json'), $jobBytes)
      Write-Status $tmp (New-Status $job)
      Move-Item -LiteralPath $tmp -Destination $Dir
    } finally {
      if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }
    }
    Answer (Get-Answer (Start-Signing))
  }
}
