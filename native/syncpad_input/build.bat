@echo off
rem Builds host\syncpad\bin\syncpad_input.dll (x64, MSVC). Run from anywhere.
setlocal
set HERE=%~dp0
set OUT=%HERE%..\..\host\syncpad\bin
set VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe
if not exist "%VSWHERE%" ( echo vswhere not found & exit /b 1 )
for /f "usebackq tokens=*" %%i in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set VS=%%i
if "%VS%"=="" ( echo MSVC x64 tools not found & exit /b 1 )
call "%VS%\VC\Auxiliary\Build\vcvars64.bat" >nul || exit /b 1
if not exist "%OUT%" mkdir "%OUT%"
pushd "%HERE%"
cl /nologo /O2 /W4 /LD /MT /GS /guard:cf syncpad_input.c /Fe"%OUT%\syncpad_input.dll" /Fo"%TEMP%\syncpad_input.obj" /link /DYNAMICBASE /NXCOMPAT /guard:cf user32.lib wtsapi32.lib
set RC=%ERRORLEVEL%
del "%OUT%\syncpad_input.exp" "%OUT%\syncpad_input.lib" 2>nul
popd
exit /b %RC%
