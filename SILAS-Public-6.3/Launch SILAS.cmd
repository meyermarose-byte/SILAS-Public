@echo off
setlocal
cd /d "%~dp0" || goto :failed
set "SILAS_LAUNCHER_DATA=%CD%\.silas-launcher"
set "SILAS_PORTABLE_PYTHON=%SILAS_LAUNCHER_DATA%\python-3.12.10\python.exe"
if exist "runtime\python.exe" set "SILAS_PORTABLE_PYTHON=%CD%\runtime\python.exe"
if not exist "launch_windows.py" goto :failed
if not exist "%SILAS_PORTABLE_PYTHON%" (
    call :get_python
    if errorlevel 1 goto :failed
)
"%SILAS_PORTABLE_PYTHON%" -E -s launch_windows.py %*
if errorlevel 1 goto :failed
exit /b 0

:get_python
echo Preparing isolated Python 3.12 for this SILAS folder...
powershell.exe -NoLogo -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; $data=$env:SILAS_LAUNCHER_DATA; $null=New-Item -ItemType Directory -Force -Path $data; $tmp=Join-Path $data ([guid]::NewGuid().ToString()); $null=New-Item -ItemType Directory -Path $tmp; try { $archive=Join-Path $tmp 'python.zip'; Invoke-WebRequest -UseBasicParsing 'https://api.nuget.org/v3-flatcontainer/python/3.12.10/python.3.12.10.nupkg' -OutFile $archive; if ((Get-FileHash -LiteralPath $archive -Algorithm SHA512).Hash -ne 'BBDA4DCF688A94211B62D50968A91B38F305D0B8D1ECD90269F74A86F8A0A4FCEBB7CA162A0753A47691EB3DF0C964009BD3D8194C6FD19AFAE8D5FD01E1CC0F') { throw 'Portable Python checksum mismatch.' }; Expand-Archive -LiteralPath $archive -DestinationPath $tmp; $target=Join-Path $data 'python-3.12.10'; try { [IO.Directory]::Move((Join-Path $tmp 'tools'), $target) } catch [IO.IOException] { if (-not (Test-Path -LiteralPath $env:SILAS_PORTABLE_PYTHON -PathType Leaf)) { throw } } } finally { Remove-Item -LiteralPath $tmp -Recurse -Force }"
exit /b %ERRORLEVEL%

:failed
echo.
echo SILAS could not launch. Extract the entire ZIP to a writable folder and check your internet connection, then try again.
if not defined CI pause
exit /b 1
