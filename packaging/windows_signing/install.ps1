# Installs the signing agent on the signing PC, from a folder that
# tools/windows_sign.py install-agent copied there out of a commit of the
# repository, with the SHA-256 it read for each file from that commit.
#
#     install.ps1 -Source <folder> -Hashes <file of "sha256  name" lines>
#
# Every file named must be in the folder with exactly its SHA-256, and the
# folder must hold nothing else. They are copied to
# %LOCALAPPDATA%\PaperPull-Signing\agent, whatever else is there removed,
# read back and checked again, and the hashes kept beside them as
# agent.sha256. Then the scheduled task "PaperPull Signing" is registered
# to run sign.ps1 as this user, only while this user is signed in, in that
# session and with no window, and never on a schedule, only when
# handoff.ps1 starts it.
param([Parameter(Mandatory = $true)][string]$Source,
      [Parameter(Mandatory = $true)][string]$Hashes)

$ErrorActionPreference = 'Stop'
$Names = @('common.ps1', 'handoff.cmd', 'handoff.ps1', 'sign.ps1', 'install.ps1', 'files.txt', 'signer.json')
$Root = Join-Path $env:LOCALAPPDATA 'PaperPull-Signing'
$Agent = Join-Path $Root 'agent'

function Get-Sha256([string]$path) {
  return (Get-FileHash -Algorithm SHA256 -LiteralPath $path).Hash.ToLowerInvariant()
}

$want = [ordered]@{}
foreach ($line in Get-Content -LiteralPath $Hashes) {
  if (-not $line) { continue }
  if ($line -cnotmatch '^([0-9a-f]{64})  ([a-z]+\.(ps1|cmd|txt|json))\z') { throw "not a hash line: $line" }
  $want[$Matches[2]] = $Matches[1]
}
if ((@($want.Keys) | Sort-Object) -join ',' -cne (($Names | Sort-Object) -join ',')) {
  throw "the hashes name $(@($want.Keys) -join ', '), not the agent's files"
}
$there = @(Get-ChildItem -LiteralPath $Source -Force | ForEach-Object { $_.Name })
if (($there | Sort-Object) -join ',' -cne (($Names | Sort-Object) -join ',')) {
  throw "the folder holds $($there -join ', '), not exactly the agent's files"
}
foreach ($name in $Names) {
  if ((Get-Sha256 (Join-Path $Source $name)) -cne $want[$name]) { throw "$name is not the file its hash names" }
}

New-Item -ItemType Directory -Force $Agent | Out-Null
foreach ($old in Get-ChildItem -LiteralPath $Agent -Force) {
  if ($Names -cnotcontains $old.Name) { Remove-Item -LiteralPath $old.FullName -Recurse -Force }
}
foreach ($name in $Names) {
  Copy-Item -LiteralPath (Join-Path $Source $name) -Destination (Join-Path $Agent $name) -Force
  if ((Get-Sha256 (Join-Path $Agent $name)) -cne $want[$name]) { throw "$name did not install whole" }
}
Set-Content -LiteralPath (Join-Path $Agent 'agent.sha256') -Encoding ascii -Value (
  @($Names | ForEach-Object { '{0}  {1}' -f $want[$_], $_ }))
foreach ($sub in 'jobs', 'logs') { New-Item -ItemType Directory -Force (Join-Path $Root $sub) | Out-Null }

$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$action = New-ScheduledTaskAction -Execute $powershell -Argument (
  '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + (Join-Path $Agent 'sign.ps1') + '"')
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 3) `
  -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable:$false
Register-ScheduledTask -TaskName 'PaperPull Signing' -Action $action -Principal $principal -Settings $settings `
  -Description 'Signs PaperPull releases with the Certum certificate, when handoff.ps1 starts it.' -Force | Out-Null
# No path or account name, since this output can be shared.
Write-Output ('installed {0} files in %LOCALAPPDATA%\PaperPull-Signing\agent, task PaperPull Signing runs as the signed-in account while signed in' -f $Names.Count)
