@echo off
REM ===========================================================================
REM  AI Finance Tool - one-click START (Windows launcher)
REM
REM  Real logic lives in scripts\start-service.ps1 (UTF-8 with BOM).
REM  This launcher is deliberately ASCII-only:
REM    the project folder name may contain non-ASCII characters, and hard-coding
REM    such a path in a .bat file risks encoding corruption. %~dp0 resolves the
REM    real path at runtime, so nothing locale-dependent is stored in this file.
REM
REM  Usage:
REM    start.bat                 start (auto-detect, safe)
REM    start.bat restart         stop existing instance of THIS service, then start
REM    start.bat status          detect only, change nothing
REM    start.bat -NoBrowser      do not open the browser
REM    start.bat -NoKill         refuse to terminate a zombie instance
REM    start.bat -NoPause        skip the "press any key" prompt (for automation)
REM ===========================================================================

setlocal EnableExtensions

set "PS1=%~dp0scripts\start-service.ps1"

if not exist "%PS1%" (
  echo [X] Missing script: "%PS1%"
  echo     Make sure the "scripts" folder sits next to this .bat file.
  exit /b 1
)

REM ---------------------------------------------------------------------------
REM  Launcher-only switch: -NoPause only controls the "press any key" prompt at
REM  the bottom of this file. It is consumed here so it is never forwarded to
REM  the PowerShell script, which has no such parameter.
REM
REM  The forwarded argument list is rebuilt token by token on purpose. Do NOT
REM  go back to a substring-strip approach (a "set ARGS" line using cmd's
REM  variable substitution syntax): when this file is called with no arguments
REM  the accumulated list is empty, that strip yields the literal text
REM  "-NoPause=" instead of an empty string, and PowerShell then aborts with a
REM  "parameter cannot be found: NoPause=" error. Fixed 2026-09-15.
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
echo  Starting AI Finance Tool backend, please wait...
echo.

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PS1%" %ARGS%
set "RC=%ERRORLEVEL%"

echo.
echo  ---------------------------------------------------------------
echo  Exit code: %RC%   (0=ok  1=precondition  2=port conflict  3=start failed  4=unexpected)
echo  ---------------------------------------------------------------

if defined NOPAUSE goto :done
pause

:done
endlocal & exit /b %RC%
