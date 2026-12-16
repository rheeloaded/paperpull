@echo off
rem The command the orchestrator runs over SSH, and the one an SSH key
rem pinned to the signing agent is forced to run. Windows PowerShell 5.1
rem stops reading a standard input of more than a few hundred kilobytes
rem that comes over SSH (measured on the signing PC), and findstr does not,
rem so findstr writes standard input to a file first and handoff.ps1 reads
rem that file. The arguments go to handoff.ps1 as they came, which checks
rem each of them, and a forced command has none, so handoff.ps1 reads
rem SSH_ORIGINAL_COMMAND instead.
setlocal
set "INBOX=%LOCALAPPDATA%\PaperPull-Signing\inbox"
if not exist "%INBOX%" mkdir "%INBOX%"
set "STDIN=%INBOX%\stdin-%RANDOM%%RANDOM%%RANDOM%.txt"
findstr "^" > "%STDIN%"
powershell -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0handoff.ps1" -StdinFile "%STDIN%" %1 %2 %3
set "CODE=%ERRORLEVEL%"
del "%STDIN%" 2>nul
exit /b %CODE%
