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
REM    stop.bat                  stop BOTH instances (public 8848 + admin 8849)
REM    stop.bat -Instance public   stop only the public instance (8848)
REM    stop.bat -Instance admin    stop only the admin instance (8849)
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
set "INSTANCE="
set "NEXT_IS_INSTANCE="

:argloop
if "%~1"=="" goto :argend
if defined NEXT_IS_INSTANCE (
  set "INSTANCE=%~1"
  set "NEXT_IS_INSTANCE="
  goto :argnext
)
if /i "%~1"=="-NoPause" goto :argskip
if /i "%~1"=="-Instance" goto :arginstance
set "ARGS=%ARGS% %~1"
goto :argnext
:arginstance
set "NEXT_IS_INSTANCE=1"
goto :argnext
:argskip
set "NOPAUSE=1"
:argnext
shift
goto :argloop
:argend

echo.
if defined INSTANCE (
  echo  Stopping AI Finance Tool backend [%INSTANCE%], please wait...
) else (
  echo  Stopping BOTH AI Finance Tool instances [public 8848 + admin 8849]...
)
echo.

REM  -PortOnly keeps each instance scoped to its own port (stopping public won't kill admin).
REM  Use sequential labels to avoid the ERRORLEVEL delayed-expansion trap inside parentheses.
if not defined INSTANCE goto :stop_both
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PS1%" %ARGS% -PortOnly -Instance %INSTANCE%
set "RC=%ERRORLEVEL%"
goto :stop_done

:stop_both
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PS1%" %ARGS% -PortOnly -Instance admin
set "RC_A=%ERRORLEVEL%"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PS1%" %ARGS% -PortOnly -Instance public
set "RC_P=%ERRORLEVEL%"
set "RC=0"
if not "%RC_A%"=="0" set "RC=%RC_A%"
if not "%RC_P%"=="0" set "RC=%RC_P%"

:stop_done

echo.
echo  ---------------------------------------------------------------
echo  Exit code: %RC%   (0=stopped/not running  2=port held by unrelated process  4=failed to stop some)
echo  ---------------------------------------------------------------

if defined NOPAUSE goto :done
pause

:done
endlocal & exit /b %RC%
