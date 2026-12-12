@echo off
setlocal enabledelayedexpansion
set "PYTHONUTF8=1"
set "HERE=%~dp0"

rem Prefer the py launcher; it is not the Microsoft Store alias.
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
if errorlevel 1 goto trypython
py -3 "%HERE%spec_loop_hook.py" cli %*
exit /b !errorlevel!

:trypython
for /f "delims=" %%P in ('where python 2^>nul') do (
  echo %%P | findstr /I /C:"WindowsApps" >nul
  if errorlevel 1 (
    "%%P" -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
    if not errorlevel 1 (
      "%%P" "%HERE%spec_loop_hook.py" cli %*
      exit /b !errorlevel!
    )
  )
)

echo spec-loop: no Python 3 found 1>&2
exit /b 1
