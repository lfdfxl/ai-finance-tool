@echo off
REM ===========================================================================
REM  AI Finance Tool - one-click RESTART (Windows launcher)
REM
REM  Stops the current backend instance(s) and starts them again in one step,
REM  so users no longer need to run stop.bat followed by start.bat manually.
REM  Used by the admin page "restart" button via the service-control API.
REM
REM  Real logic lives in scripts\start-service.ps1 and scripts\stop-service.ps1.
REM  This launcher is deliberately ASCII-only (see start.bat for the reason).
REM
REM  Usage:
REM    restart.bat                  restart BOTH instances (public + admin)
REM    restart.bat -Instance public  restart only the public instance (8848)
REM    restart.bat -Instance admin   restart only the admin instance (8849)
REM    restart.bat -NoBrowser        do not open the browser after restart
REM    restart.bat -NoPause          skip the "press any key" prompt (automation)
REM ===========================================================================

setlocal EnableExtensions

set "STOP=%~dp0stop.bat"
set "START=%~dp0start.bat"

REM ---------------------------------------------------------------------------
REM  Parse the handful of switches we understand and rebuild the forwarded
REM  argument lists for stop/start separately. -NoBrowser belongs to start only
REM  (stop-service.ps1 has no such parameter); -NoPause/-Instance go to both.
REM ---------------------------------------------------------------------------
set "NOPAUSE="
set "NOBROWSER="
set "INSTANCE="
set "NEXT_IS_INSTANCE="
set "STOP_ARGS="
set "START_ARGS="

:argloop
if "%~1"=="" goto :argend
if defined NEXT_IS_INSTANCE (
  set "INSTANCE=%~1"
  set "NEXT_IS_INSTANCE="
  goto :argnext
)
if /i "%~1"=="-NoPause" goto :nopause
if /i "%~1"=="-NoBrowser" goto :nobrowser
if /i "%~1"=="-Instance" goto :arginstance
REM  Unknown args: pass through to start only (harmless for most cases)
set "START_ARGS=%START_ARGS% %~1"
goto :argnext
:nopause
set "NOPAUSE=1"
goto :argnext
:nobrowser
set "NOBROWSER=1"
set "START_ARGS=%START_ARGS% -NoBrowser"
goto :argnext
:arginstance
set "NEXT_IS_INSTANCE=1"
goto :argnext
:argnext
shift
goto :argloop
:argend

if defined INSTANCE (
  set "STOP_ARGS=%STOP_ARGS% -Instance %INSTANCE%"
  set "START_ARGS=%START_ARGS% -Instance %INSTANCE%"
)

REM  Internal steps MUST never pause: this is the main fix. Previously -NoPause
REM  was only forwarded when the user passed it explicitly, so a double-click
REM  (no args) made stop.bat block at "press any key" and START never ran.
set "STOP_ARGS=%STOP_ARGS% -NoPause"
set "START_ARGS=%START_ARGS% -NoPause"

echo.
echo  Restarting AI Finance Tool backend, please wait...
echo.

echo  --- Step 1/2: STOP ---
call "%STOP%" %STOP_ARGS%
set "RC_STOP=%ERRORLEVEL%"
REM  No if (...) block here: a parenthesis block plus nested bat exit codes
REM  previously swallowed Step 2. Use a plain label jump instead.
if "%RC_STOP%"=="0" goto :after_stop
echo  [!] Stop returned %RC_STOP%; continuing to start anyway.
:after_stop

echo.
echo  --- Step 2/2: START ---
call "%START%" %START_ARGS%
set "RC=%ERRORLEVEL%"

echo.
echo  ---------------------------------------------------------------
echo  Restart exit code: %RC%   (0=ok, see start.bat for other codes)
echo  ---------------------------------------------------------------

if defined NOPAUSE goto :done
pause

:done
endlocal & exit /b %RC%
