@echo off
setlocal EnableExtensions
rem ===========================================================================
rem  ADR play monitor - setup
rem
rem  Copies adr_play_monitor.py to %DEST%, installs Python 3 for this user if it
rem  is missing, checks that ADR's database share can be read, and registers a
rem  Task Scheduler task that keeps the monitor running in the background with
rem  no window: it is started every 5 minutes (a copy that is already running
rem  makes the new one exit at once), so it also comes back after a restart or
rem  a crash, as soon as this user is logged on.
rem
rem    install.bat              install, or update to the files next to it
rem    install.bat uninstall    remove the task and stop the monitor (logs stay)
rem ===========================================================================

set "TASK=ADR Play Monitor"
set "DEST=C:\ADR_Play_Monitor"
set "DATA=\\10.0.0.3\adr4\DATA"
set "OUT=%DEST%\adr_plays"
set "PY_VER=3.12.8"
rem Optional: where to download adr_play_monitor.py from when it isn't next to this file.
set "BASE_URL=https://raw.githubusercontent.com/TecnicaRuc/adr-play-monitor/main"
rem The folders above can also be set from outside, e.g. set ADRMON_DEST=D:\ADR_Play_Monitor
if defined ADRMON_DEST set "DEST=%ADRMON_DEST%"
if defined ADRMON_DATA set "DATA=%ADRMON_DATA%"
set "OUT=%DEST%\adr_plays"

set "SRC=%~dp0"
if /i "%~1"=="uninstall" goto :uninstall

echo ==== ADR play monitor setup ====
echo   install folder : %DEST%
echo   reads ADR from : %DATA%
echo   logs go to     : %OUT%
echo.

rem --- 1. Python ---------------------------------------------------------------
call :find_python
if defined PYW goto :have_python
echo Python 3 was not found: installing Python %PY_VER% for this user only...
call :install_python
if errorlevel 1 goto :fail
call :find_python
if not defined PYW (
  echo Python was installed but pythonw.exe could not be found.
  goto :fail
)
:have_python
echo [ok] Python: %PY%

rem --- 2. Files -----------------------------------------------------------------
call :stop_running
if not exist "%DEST%" mkdir "%DEST%"
if not exist "%DEST%" (
  echo Could not create %DEST%.
  goto :fail
)
if exist "%SRC%adr_play_monitor.py" (
  if /i not "%SRC%"=="%DEST%\" copy /y "%SRC%adr_play_monitor.py" "%DEST%\" >nul
) else (
  if not defined BASE_URL (
    echo adr_play_monitor.py must be in the same folder as this file.
    goto :fail
  )
  call :download "%BASE_URL%/adr_play_monitor.py" "%DEST%\adr_play_monitor.py"
)
if not exist "%DEST%\adr_play_monitor.py" (
  echo Copying adr_play_monitor.py failed.
  goto :fail
)
"%PY%" -c "import json,sys; json.dump({'data': sys.argv[1], 'out': sys.argv[2], 'interval': 15}, open(sys.argv[3], 'w'), indent=1)" "%DATA%" "%OUT%" "%DEST%\settings.json"
if errorlevel 1 goto :fail
echo [ok] Files in %DEST%

rem --- 3. Can this PC read ADR? -------------------------------------------------
"%PY%" "%DEST%\adr_play_monitor.py" run --once >nul 2>&1
if errorlevel 1 (
  echo.
  echo Could not read ADR's database at %DATA%.
  echo Check that this PC can open that folder in Explorer, then run this again.
  echo Details: %OUT%\monitor.log
  goto :fail
)
echo [ok] ADR's database can be read

rem --- 4. Background task ----------------------------------------------------------
schtasks /Create /TN "%TASK%" /SC MINUTE /MO 5 /IT /F /TR "\"%PYW%\" \"%DEST%\adr_play_monitor.py\" run" >nul
if errorlevel 1 (
  echo Could not create the scheduled task.
  goto :fail
)
rem Best effort: no 3-day time limit, keep running on battery. Older Windows: skipped.
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit 0 -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew; Set-ScheduledTask -TaskName '%TASK%' -Settings $s | Out-Null" >nul 2>&1
schtasks /Run /TN "%TASK%" >nul
echo [ok] Task "%TASK%" created and started
echo.
echo Done. The monitor runs in the background, without a window, whenever this
echo user is logged on, and restarts by itself within 5 minutes after a restart.
echo   plays : %OUT%\YYYY\MM\adr_plays_YYYYMMDD.csv
echo   status: %OUT%\monitor.log
echo   report: "%PY%" "%DEST%\adr_play_monitor.py" report 2026-12-10 23
echo   remove: "%~f0" uninstall
goto :end

rem ===========================================================================
:uninstall
schtasks /Delete /TN "%TASK%" /F >nul 2>&1
call :stop_running
echo Task "%TASK%" removed and the monitor stopped. Logs kept in %OUT%.
goto :end

rem ===========================================================================
:find_python
rem Sets PY (python.exe) and PYW (pythonw.exe) to a Python 3.8+, if there is one.
rem Python's answer is read as UTF-8, so accented folder names (C:\Users\Tecnica with
rem an accent) survive. The Microsoft Store Python is skipped: Task Scheduler often
rem can't start it.
set "PY="
set "PYW="
set "OLDCP="
for /f "tokens=2 delims=:" %%c in ('chcp') do set /a OLDCP=%%c
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
for /f "delims=" %%p in ('py -3 -c "import sys; assert sys.version_info >= (3, 8); print(sys.executable)" 2^>nul') do set "PY=%%p"
if defined PY call :skip_store
if not defined PY for /f "delims=" %%p in ('python -c "import sys; assert sys.version_info >= (3, 8); print(sys.executable)" 2^>nul') do set "PY=%%p"
if defined PY call :skip_store
set "PYTHONIOENCODING="
if defined OLDCP chcp %OLDCP% >nul
if not defined PY for /d %%d in ("%LOCALAPPDATA%\Programs\Python\Python3*") do if exist "%%d\python.exe" set "PY=%%d\python.exe"
if not defined PY exit /b 0
for %%f in ("%PY%") do set "PYW=%%~dpfpythonw.exe"
if not exist "%PYW%" set "PYW="
exit /b 0

:skip_store
rem Forget PY when it is the Microsoft Store Python (under ...\WindowsApps\).
set "PYCHK=%PY:\WindowsApps\=%"
if not "%PYCHK%"=="%PY%" set "PY="
exit /b 0

:install_python
set "WINVER="
for /f "tokens=4,5 delims=[]. " %%a in ('ver') do if not defined WINVER set "WINVER=%%a.%%b"
rem Python 3.12 needs Windows 8.1 or newer; Windows 7 and 8 get 3.8, the last for them.
if "%WINVER%"=="6.1" set "PY_VER=3.8.10"
if "%WINVER%"=="6.2" set "PY_VER=3.8.10"
set "PYARCH=-amd64"
if /i "%PROCESSOR_ARCHITECTURE%"=="x86" if not defined PROCESSOR_ARCHITEW6432 set "PYARCH="
set "PYSETUP=%TEMP%\python-%PY_VER%-setup.exe"
call :download "https://www.python.org/ftp/python/%PY_VER%/python-%PY_VER%%PYARCH%.exe" "%PYSETUP%"
if not exist "%PYSETUP%" (
  echo Downloading Python failed. Install Python 3 from python.org, then run this again.
  exit /b 1
)
"%PYSETUP%" /quiet InstallAllUsers=0 PrependPath=1 Include_test=0 Include_launcher=1 InstallLauncherAllUsers=0
if errorlevel 1 (
  echo The Python installer failed. Install Python 3 from python.org, then run this again.
  exit /b 1
)
del "%PYSETUP%" >nul 2>&1
exit /b 0

:download
rem :download URL FILE  - curl.exe when Windows has it, PowerShell otherwise.
del "%~2" >nul 2>&1
where curl.exe >nul 2>&1
if not errorlevel 1 (
  curl.exe -fsSL -o "%~2" "%~1"
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = 3072; (New-Object Net.WebClient).DownloadFile('%~1', '%~2')"
)
exit /b 0

:stop_running
rem Stops the running copy (its pid is in monitor.pid), only if that pid is pythonw.exe.
if not exist "%OUT%\monitor.pid" exit /b 0
set /p RUNPID=<"%OUT%\monitor.pid"
if defined RUNPID taskkill /F /FI "PID eq %RUNPID%" /FI "IMAGENAME eq pythonw.exe" >nul 2>&1
del "%OUT%\monitor.pid" >nul 2>&1
exit /b 0

rem ===========================================================================
:fail
echo.
echo Setup did NOT finish.
if /i not "%~1"=="nopause" pause
exit /b 1

:end
if /i not "%~1"=="nopause" if /i not "%~1"=="uninstall" pause
exit /b 0
