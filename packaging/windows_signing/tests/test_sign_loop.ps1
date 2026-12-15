# The installed sign.ps1's loop and its log, with signtool replaced, run on
# the signing PC by `python tools/windows_sign.py test-agent` in a folder of
# its own, so no real job, log or signature is touched. It prints one line
# a check and exits 1 on any that fails.
$ErrorActionPreference = 'Stop'
$installed = Join-Path $env:LOCALAPPDATA 'PaperPull-Signing\agent'
. (Join-Path $installed 'sign.ps1')

$here = Join-Path $env:TEMP ('paperpull-sign-loop-' + [guid]::NewGuid().ToString('N'))
$Root = $here
$JobsDir = Join-Path $here 'jobs'
$Log = Join-Path $here 'logs\sign.log'
New-Item -ItemType Directory -Force (Split-Path $Log) | Out-Null
$wrong = 0
function Check([bool]$ok, [string]$what) {
  if ($ok) { Write-Output "ok    $what" } else { Write-Output "WRONG $what"; $script:wrong++ }
}

# signtool that never finishes, and SimplySign that always answers, as when
# the timestamp server hangs.
$script:tries = 0
function Start-SignTool([string[]]$arguments, [string]$tag) {
  $script:tries++
  $p = [pscustomobject]@{ Id = 0 }
  $p | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { param($ms) return $false }
  return [pscustomobject]@{ Process = $p; Out = (Join-Path $Root 'none.out'); Err = (Join-Path $Root 'none.err') }
}
function Stop-Tree($process) { }
function Wait-SimplySign($status, [string]$dir) { return $true }

try {
  $setup = 'PaperPull-0.78.0-setup.exe'
  $commit = '0123456789abcdef0123456789abcdef01234567'
  $id = 'release-0.78.0-1-0123456789ab'
  $dir = Get-PhaseDir $id '2-5'
  New-Item -ItemType Directory -Force (Join-Path $dir 'in') | Out-Null
  [IO.File]::WriteAllBytes((Join-Path $dir "in\$setup"), [byte[]](77, 90))
  $job = [pscustomobject][ordered]@{
    kind = 'paperpull-signing-job'; job_id = $id; mode = 'release'; version = '0.78.0'; commit = $commit
    run_id = 1; phase = 2; package_run = 5
    files = @([pscustomobject][ordered]@{ path = $setup; sha256 = (Get-Sha256 (Join-Path $dir "in\$setup")) })
  }
  Check (-not (Test-Job $job)) "the test's job is a job ($(Test-Job $job))"
  [IO.File]::WriteAllText((Join-Path $dir 'job.json'), ($job | ConvertTo-Json -Depth 5))
  Write-Status $dir (New-Status $job)
  Invoke-Job $dir
  $status = Read-Status $dir
  Check ($script:tries -eq 3) "signtool that runs out of time is tried three times, not $($script:tries)"
  Check ($status.state -like 'failed:signtool_timeout*') "then the job fails as signtool_timeout, it is $($status.state)"
  Check ($status.state -like 'failed:signtool*') 'which handoff.ps1 retry takes'

  # What signtool and Windows say names this account's folders.
  $said = "SignTool Error: could not open $env:LOCALAPPDATA\PaperPull-Signing\jobs\x\work\a.exe, " +
    "C:\Users\$env:USERNAME\Desktop\b.exe and $($env:USERPROFILE -replace '\\', '/')/c.exe on $env:COMPUTERNAME"
  $kept = Protect-Text $said
  Check ($kept -notmatch [regex]::Escape($env:USERNAME)) "no account name is kept: $kept"
  Check ($kept -notmatch [regex]::Escape($env:COMPUTERNAME) -and $kept -match '%COMPUTERNAME%') "no computer name is kept: $kept"
  Check ($kept -match '%LOCALAPPDATA%\\PaperPull-Signing\\jobs') 'the folder below the account is kept, to tell what failed'
  Fail $status $dir ('error ' + $said)
  $text = (Get-Content -LiteralPath $Log -Raw) + (Get-Content -LiteralPath (Join-Path $dir 'status.json') -Raw)
  Check ($text -notmatch [regex]::Escape($env:USERNAME)) 'sign.log and status.json hold no account name'
  Check ($text -notmatch [regex]::Escape($env:USERPROFILE)) 'nor the profile folder'
  Check ($text -notmatch [regex]::Escape(($env:USERPROFILE -replace '\\', '\\'))) 'nor it written as JSON writes it'
} finally {
  Remove-Item -LiteralPath $here -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Output ('{0} wrong' -f $wrong)
if ($wrong) { exit 1 }
