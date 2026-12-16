# The installed agent's Test-Job, run over every case in job_cases.json,
# which tools/windows_sign.py's check_job answers the same way in
# core/tests. Run on the signing PC by `python tools/windows_sign.py
# test-agent`. It prints one line a case and exits 1 on any that differs.
$ErrorActionPreference = 'Stop'
$AgentDir = Join-Path $env:LOCALAPPDATA 'PaperPull-Signing\agent'
. (Join-Path $AgentDir 'common.ps1')

$cases = (Get-Content -LiteralPath (Join-Path $PSScriptRoot 'job_cases.json') -Raw | ConvertFrom-Json).cases
$wrong = 0
foreach ($case in $cases) {
  $why = $null
  try {
    $job = $case.json | ConvertFrom-Json
    $why = Test-Job $job
  } catch {
    $why = 'threw ' + $_.Exception.Message
  }
  $ok = -not $why
  if ($ok -eq [bool]$case.ok) { $mark = 'ok    ' } else { $mark = 'WRONG '; $wrong++ }
  Write-Output ('{0}{1}: {2}' -f $mark, $case.name, $(if ($why) { $why } else { 'taken' }))
}
foreach ($id in 'release-0.78.0-49546976544-0123456789ab', 'rehearsal-0.78.0-1-0123456789ab') {
  if (-not (Test-JobId $id)) { Write-Output "WRONG job id refused: $id"; $wrong++ }
}
foreach ($id in 'release-0.78.0-1-0123456789ab' + "`n", '..\x', 'release-0.78.0-1-0123456789AB',
                'release-0.78.0-1-0123456789a', '', '0.78.0-1-0123456789ab', 'test-0.78.0-1-0123456789ab') {
  if (Test-JobId $id) { Write-Output "WRONG job id taken: $id"; $wrong++ }
}
foreach ($phase in '1', '2-49552764947') {
  if (-not (Test-PhaseWord $phase)) { Write-Output "WRONG phase refused: $phase"; $wrong++ }
}
foreach ($phase in '2', '3', '2-', '2-x', '1-5', ('1' + "`n"), '..') {
  if (Test-PhaseWord $phase) { Write-Output "WRONG phase taken: $phase"; $wrong++ }
}
Write-Output ('{0} cases, {1} wrong' -f @($cases).Count, $wrong)
if ($wrong) { exit 1 }
