@echo off
rem SnapCast USB Manager - Windows launcher.
rem Starts the program bundle next to this file, whatever drive letter the USB drive received.
setlocal
set "HERE=%~dp0"
if exist "%HERE%Core\windows\SnapCast.exe" (
    start "" "%HERE%Core\windows\SnapCast.exe" %*
    exit /b 0
)
rem Source distribution: needs Python 3.10+ with PySide6 installed on this computer.
where pyw >nul 2>&1 && ( start "" pyw -3 "%HERE%SnapCast.py" %* & exit /b 0 )
where pythonw >nul 2>&1 && ( start "" pythonw "%HERE%SnapCast.py" %* & exit /b 0 )
echo SnapCast could not find its Windows program files (Core\windows\SnapCast.exe)
echo or a Python 3 installation to run the source version.
pause
exit /b 1
