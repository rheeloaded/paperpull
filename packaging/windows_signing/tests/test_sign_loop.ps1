# The installed sign.ps1's loop and its log, with signtool replaced, run on
# the signing PC by `python tools/windows_sign.py test-agent` in a folder of
# its own, so no real job, log or signature is touched. Real signed
# installers from earlier jobs are copied in, read only. It prints one line
# a check and exits 1 on any that fails.
$ErrorActionPreference = 'Stop'
$installed = Join-Path $env:LOCALAPPDATA 'PaperPull-Signing\agent'
. (Join-Path $installed 'sign.ps1')
$realJobs = $JobsDir

$here = Join-Path $env:TEMP ('paperpull-sign-loop-' + [guid]::NewGuid().ToString('N'))
$Root = $here
$JobsDir = Join-Path $here 'jobs'
$RawDir = Join-Path $here 'raw'
$Log = Join-Path $here 'logs\sign.log'
New-Item -ItemType Directory -Force (Split-Path $Log) | Out-Null
$wrong = 0
function Check([bool]$ok, [string]$what) {
  if ($ok) { Write-Output "ok    $what" } else { Write-Output "WRONG $what"; $script:wrong++ }
}
$private = @($env:USERNAME, $env:COMPUTERNAME, $env:USERPROFILE, ($env:USERPROFILE -replace '\\', '\\')) | Where-Object { $_ }
function Test-Private([string]$text) {
  foreach ($p in $private) { if ($text -match [regex]::Escape($p)) { return $true } }
  return $false
}

function New-TestJob([string]$version, [string]$phaseWord, [string]$inFile, [string]$outFile) {
  $setup = "PaperPull-$version-setup.exe"
  $id = "release-$version-1-0123456789ab"
  $dir = Get-PhaseDir $id $phaseWord
  New-Item -ItemType Directory -Force (Join-Path $dir 'in'), (Join-Path $dir 'out') | Out-Null
  if ($inFile) { Copy-Item -LiteralPath $inFile -Destination (Join-Path $dir "in\$setup") }
  else { [IO.File]::WriteAllBytes((Join-Path $dir "in\$setup"), [byte[]](77, 90)) }
  if ($outFile) { Copy-Item -LiteralPath $outFile -Destination (Join-Path $dir "out\$setup") }
  $job = [pscustomobject][ordered]@{
    kind = 'paperpull-signing-job'; job_id = $id; mode = 'release'; version = $version
    commit = '0123456789abcdef0123456789abcdef01234567'; run_id = 1; phase = 2
    package_run = [long]$phaseWord.Substring(2)
    files = @([pscustomobject][ordered]@{ path = $setup; sha256 = (Get-Sha256 (Join-Path $dir "in\$setup")) })
  }
  [IO.File]::WriteAllText((Join-Path $dir 'job.json'), ($job | ConvertTo-Json -Depth 5))
  Write-Status $dir (New-Status $job)
  return $dir
}

# signtool that never finishes, and SimplySign that always answers, as when
# the timestamp server hangs.
$script:tries = 0
function Start-SignTool([string[]]$arguments, [string]$tag) {
  $script:tries++
  New-Item -ItemType Directory -Force $RawDir | Out-Null
  $out = Join-Path $RawDir "fake-$($script:tries).out"
  Set-Content -LiteralPath $out -Value "SignTool Error: $env:USERPROFILE\x.exe"
  $p = [pscustomobject]@{ Id = 0 }
  $p | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { param($ms) return $false }
  return [pscustomobject]@{ Process = $p; Out = $out; Err = (Join-Path $RawDir 'none.err') }
}
function Stop-Tree($process) { }
function Wait-SimplySign($status, [string]$dir) { return $true }

try {
  $dir = New-TestJob '0.78.0' '2-5' $null $null
  Invoke-Job $dir
  $status = Read-Status $dir
  Check ($script:tries -eq 3) "signtool that runs out of time is tried three times, not $($script:tries)"
  Check ($status.state -like 'failed:signtool_timeout*') "then the job fails as signtool_timeout, it is $($status.state)"
  Check ($status.state -like 'failed:signtool*') 'which handoff.ps1 retry takes'
  Check (@(Get-ChildItem -LiteralPath $RawDir -File).Count -eq 0) 'signtool output is deleted once read'

  # Free text, as signtool and Windows write it, never reaches the log.
  $said = "SignTool Error: could not open $env:LOCALAPPDATA\PaperPull-Signing\jobs\x\a.exe, " +
    "D:\Data\$env:USERNAME\b.exe and $($env:USERPROFILE -replace '\\', '/')/c.exe on $env:COMPUTERNAME"
  $kept = Protect-Text $said
  Check (-not (Test-Private $kept)) "no account, computer or folder is kept: $kept"
  $fixed = 'release-0.78.0-1-0123456789ab p2-5: signtool failed on python\DLLs\libffi-8.dll, try 2, key_unavailable exit 1'
  Check ((Protect-Text $fixed) -ceq $fixed) "a fixed message is kept whole: $(Protect-Text $fixed)"
  $done = 'release-0.78.0-1-0123456789ab p2: signed 1 files'
  Check ((Protect-Text $done) -ceq $done) "the line a phase 2 ends with is kept whole: $(Protect-Text $done)"
  Fail $status $dir ('error ' + $said)
  Set-Waiting $status $dir $said
  $text = (Get-Content -LiteralPath $Log -Raw) + (Get-Content -LiteralPath (Join-Path $dir 'status.json') -Raw)
  Check (-not (Test-Private $text)) 'sign.log and status.json hold no account, computer or folder'

  # What a stopped run left is swept when the task starts.
  New-Item -ItemType Directory -Force $RawDir | Out-Null
  Set-Content -LiteralPath (Join-Path $RawDir 'signtool-file-x.out') -Value $said
  Set-Content -LiteralPath (Join-Path (Split-Path $Log) 'signtool-file.err') -Value $said
  Clear-RawOutput
  Check (@(Get-ChildItem -LiteralPath $RawDir -File).Count -eq 0 -and
         @(Get-ChildItem -LiteralPath (Split-Path $Log) -File -Filter 'signtool-*').Count -eq 0) 'raw output left behind is swept'

  # A signed installer moved to out\ before its record was written.
  $signedJobs = @(Get-ChildItem -LiteralPath $realJobs -Directory -ErrorAction SilentlyContinue |
    ForEach-Object { Get-ChildItem -LiteralPath $_.FullName -Directory -Filter 'p2-*' } |
    Where-Object { (Read-Status $_.FullName).state -ceq 'signed' })
  if ($signedJobs.Count -lt 2) {
    Write-Output 'skip  keeping a signed file: fewer than two signed installers on this PC'
  } else {
    $a = $signedJobs[0].FullName; $b = $signedJobs[1].FullName
    $aIn = @(Get-ChildItem -LiteralPath (Join-Path $a 'in') -File)[0]
    $aOut = Join-Path (Join-Path $a 'out') $aIn.Name
    $bIn = @(Get-ChildItem -LiteralPath (Join-Path $b 'in') -File)[0]
    $version = $aIn.Name -replace '^PaperPull-(.+)-setup\.exe$', '$1'
    $script:tries = 0
    $dir = New-TestJob $version '2-6' $aIn.FullName $aOut
    Invoke-Job $dir
    $status = Read-Status $dir
    Check ($status.state -ceq 'signed' -and $script:tries -eq 0) "a signed file in out\ that is its input signed is kept, $($status.state), signtool $($script:tries) times"
    Check ($status.files.($aIn.Name).signed_sha256 -ceq (Get-Sha256 $aOut)) 'and its hash recorded'
    $dir = New-TestJob $version '2-7' $bIn.FullName $aOut
    Invoke-Job $dir
    $status = Read-Status $dir
    Check ($status.state -like 'failed:output_changed*') "one signed from another input is not, $($status.state)"
  }
} finally {
  Remove-Item -LiteralPath $here -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Output ('{0} wrong' -f $wrong)
if ($wrong) { exit 1 }
