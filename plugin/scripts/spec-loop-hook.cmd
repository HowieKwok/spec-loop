@echo off
setlocal enabledelayedexpansion
set "PYTHONUTF8=1"
set "HERE=%~dp0"

rem Prefer the py launcher; it is not the Microsoft Store alias.
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
if errorlevel 1 goto trypython
py -3 "%HERE%spec_loop_hook.py" hook %*
exit /b !errorlevel!

:trypython
for /f "delims=" %%P in ('where python 2^>nul') do (
  echo %%P | findstr /I /C:"WindowsApps" >nul
  if errorlevel 1 (
    "%%P" -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
    if not errorlevel 1 (
      "%%P" "%HERE%spec_loop_hook.py" hook %*
      exit /b !errorlevel!
    )
  )
)

rem No usable Python: drain stdin if possible, then answer no-change.
more >nul 2>nul
echo {}
exit /b 0
