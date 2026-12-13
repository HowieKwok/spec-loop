@echo off
setlocal
set "HERE=%~dp0"
set "FORM=unknown"
:parse
if "%~1"=="" goto check
if "%~1"=="--form" (set "FORM=%~2" & shift & shift & goto parse)
shift
goto parse
:check
if not exist "%CLAUDE_PROJECT_DIR%\.claude\state\spec-loop\mode.json" goto fast
if defined PROBE_MARKER echo %FORM% python>>"%PROBE_MARKER%"
python "%HERE%p3_hook.py" %*
exit /b %errorlevel%
:fast
if defined PROBE_MARKER echo %FORM% fast-path>>"%PROBE_MARKER%"
more >nul 2>nul
echo {}
exit /b 0
