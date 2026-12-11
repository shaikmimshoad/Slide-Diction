@echo off
REM Slide Diction Native Messaging Host Uninstaller

set HOST_NAME=slidediction
set REG_ROOT=HKCU

if "%1"=="HKLM" (
    net session >nul 2>&1
    if %errorLevel% == 0 (
        set REG_ROOT=HKLM
        echo Uninstalling for ALL USERS (HKLM)...
    ) else (
        echo WARNING: HKLM requested but not running as Admin. Falling back to HKCU.
        set REG_ROOT=HKCU
    )
) else (
    echo Uninstalling for CURRENT USER (HKCU)...
)

echo Removing registry entries...

reg delete "%REG_ROOT%\Software\Google\Chrome\NativeMessagingHosts\%HOST_NAME%" /f 2>nul
reg delete "%REG_ROOT%\Software\Microsoft\Edge\NativeMessagingHosts\%HOST_NAME%" /f 2>nul

echo.
echo Native messaging host unregistered.
echo Note: The files in %APPDATA%\SlideDiction\ were NOT removed.
echo To fully remove, delete: %APPDATA%\SlideDiction\slidediction_host.json and slidediction_native_host.exe
echo.
pause