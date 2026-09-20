@echo off
REM ===========================================================================
REM  AI Finance Tool - one-click STOP (Windows launcher)
REM
REM  Real logic lives in scripts\stop-service.ps1 (UTF-8 with BOM).
REM  This launcher is deliberately ASCII-only (see start.bat for the reason).
REM
REM  Safety: only processes whose command line matches THIS service
REM  (uvicorn + app.main) are ever terminated. A port held by an unrelated
REM  program is reported, never killed.
REM
REM  Usage:
REM    stop.bat                  stop this service (all its processes)
REM    stop.bat status           detect only, change nothing
REM    stop.bat -PortOnly        only handle the configured port
REM    stop.bat -KeepPidFile     keep the PID file after stopping
REM    stop.bat -NoPause         skip the "press any key" prompt (for automation)
REM ===========================================================================

setlocal EnableExtensions

set "PS1=%~dp0scripts\stop-service.ps1"

if not exist "%PS1%" (
  echo [X] Missing script: "%PS1%"
  echo     Make sure the "scripts" folder sits next to this .bat file.
  exit /b 1
)

REM ---------------------------------------------------------------------------
REM  Launcher-only switch: -NoPause only controls the "press any key" prompt at
REM  the bottom of this file. Consumed here, never forwarded to PowerShell.
REM  The argument list is rebuilt token by token; see start.bat for why a
REM  substring strip is unsafe. Fixed 2026-09-15.
REM ---------------------------------------------------------------------------
set "NOPAUSE="
set "ARGS="

:argloop
if "%~1"=="" goto :argend
if /i "%~1"=="-NoPause" goto :argskip
set "ARGS=%ARGS% %~1"
goto :argnext
:argskip
set "NOPAUSE=1"
:argnext
shift
goto :argloop
:argend

echo.
echo  Stopping AI Finance Tool backend, please wait...
echo.

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PS1%" %ARGS%
set "RC=%ERRORLEVEL%"

echo.
echo  ---------------------------------------------------------------
echo  Exit code: %RC%   (0=stopped/not running  2=port held by unrelated process  4=failed to stop some)
echo  ---------------------------------------------------------------

if defined NOPAUSE goto :done
pause

:done
endlocal & exit /b %RC%
