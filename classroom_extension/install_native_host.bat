@echo off
REM Slide Diction Native Messaging Host Installer
REM Run as Administrator for HKLM (all users) or without for HKCU (current user)
REM Usage: install_native_host.bat [HKCU|HKLM]

set HOST_NAME=slidediction
set TARGET_DIR=%APPDATA%\SlideDiction
set HOST_JSON=%TARGET_DIR%\slidediction_host.json
set HOST_EXE=%TARGET_DIR%\slidediction_native_host.exe

echo ========================================
echo Slide Diction Native Messaging Host Installer
echo ========================================
echo.

REM Check if running as admin for HKLM
set REG_ROOT=HKCU
if "%1"=="HKLM" (
    net session >nul 2>&1
    if %errorLevel% == 0 (
        set REG_ROOT=HKLM
        echo Installing for ALL USERS (HKLM)...
    ) else (
        echo WARNING: HKLM requested but not running as Admin. Falling back to HKCU.
        set REG_ROOT=HKCU
    )
) else (
    echo Installing for CURRENT USER (HKCU)..
)

echo Target directory: %TARGET_DIR%
echo.

REM Create target directory
if not exist "%TARGET_DIR%" (
    mkdir "%TARGET_DIR%"
    echo Created directory: %TARGET_DIR%
)

REM Check if host executable exists
if not exist "%HOST_EXE%" (
    echo.
    echo ERROR: Native host executable not found at:
    echo   %HOST_EXE%
    echo.
    echo Please compile slidediction_native_host.py first:
    echo   pyinstaller --onefile --name slidediction_native_host slidediction_native_host.py
    echo Then copy the .exe from dist/ to %TARGET_DIR%\
    echo.
    pause
    exit /b 1
)

REM Update the JSON manifest with correct extension ID
echo.
echo Updating manifest with extension ID...
echo Current manifest:
type "%HOST_JSON%"

set /p EXT_ID=Enter your Chrome Extension ID (from chrome://extensions, Developer mode):
if "%EXT_ID%"=="" (
    echo No extension ID provided. Using placeholder.
    set EXT_ID=YOUR_EXTENSION_ID_HERE
)

REM Update allowed_origins in JSON
powershell -Command ^
    "$json = Get-Content '%HOST_JSON%' -Raw | ConvertFrom-Json; " ^
    "$json.allowed_origins = @('chrome-extension://%EXT_ID%/'); " ^
    "$json | ConvertTo-Json -Depth 5 | Set-Content '%HOST_JSON%' -Encoding UTF8"

echo Updated manifest:
type "%HOST_JSON%"

echo.
echo Registering native messaging host...

REM Register in Windows Registry
reg add "%REG_ROOT%\Software\Google\Chrome\NativeMessagingHosts\%HOST_NAME%" /ve /d "%HOST_JSON%" /f
if errorlevel 1 (
    echo Failed to register for Chrome. Trying with PowerShell...
    powershell -Command "New-ItemProperty -Path 'Registry::%REG_ROOT%\Software\Google\Chrome\NativeMessagingHosts\%HOST_NAME%' -Name '(Default)' -Value '%HOST_JSON%' -PropertyType String -Force"
)

reg add "%REG_ROOT%\Software\Microsoft\Edge\NativeMessagingHosts\%HOST_NAME%" /ve /d "%HOST_JSON%" /f
if errorlevel 1 (
    echo Failed to register for Edge. Trying with PowerShell...
    powershell -Command "New-ItemProperty -Path 'Registry::%REG_ROOT%\Software\Microsoft\Edge\NativeMessagingHosts\%HOST_NAME%' -Name '(Default)' -Value '%HOST_JSON%' -PropertyType String -Force"
)

echo.
echo ========================================
echo Installation complete!
echo ========================================
echo.
echo Host name: %HOST_NAME%
echo Manifest: %HOST_JSON%
echo Executable: %HOST_EXE%
echo Registry root: %REG_ROOT%
echo.
echo To uninstall, run: uninstall_native_host.bat [%REG_ROOT%]
echo.
pause