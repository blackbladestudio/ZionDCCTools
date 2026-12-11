@echo off
rem 仅注销当前用户的 ZionTools.mod 注册文件，保留 Documents\maya\ZionTools_UserData 下的收藏、热键与 LegacyHH。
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
