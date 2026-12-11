@echo off
rem Unregister ZionTools.mod for the current user; keeps ZionTools_UserData and LegacyHH untouched.
rem Keep this file ASCII + CRLF because cmd.exe on CP936 mis-parses LF / UTF-8 lead bytes.
setlocal

for /f "usebackq delims=" %%D in (`powershell -NoProfile -Command "[Environment]::GetFolderPath('MyDocuments')"`) do set "DOCS=%%D"
set "MOD_FILE=%DOCS%\maya\modules\ZionTools.mod"

if exist "%MOD_FILE%" (
	del /f /q "%MOD_FILE%"
	echo Removed: %MOD_FILE%
) else (
	echo Not installed: %MOD_FILE%
)
echo User data kept at: %DOCS%\maya\ZionTools_UserData
echo Restart Maya to finish unloading "ZionTools".
if /i not "%~1"=="/nopause" pause
exit /b 0
