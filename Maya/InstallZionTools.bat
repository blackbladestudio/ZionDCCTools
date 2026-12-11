@echo off
rem 注册当前目录下的 Maya\ZionTools 模块到全部已安装的 Windows Maya 版本（无需管理员权限）。
rem 传入 /nopause 可跳过末尾暂停，供 BlackBladeHub 或 Install_ZionTools.py 静默调用。
setlocal

set "SCRIPT_DIR=%~dp0"
set "MODULE_ROOT=%SCRIPT_DIR%ZionTools"
if not exist "%MODULE_ROOT%\scripts\ZionInitMenu.py" (
	echo ERROR: %MODULE_ROOT%\scripts\ZionInitMenu.py not found. Ensure the release package is fully extracted.
	if /i not "%~1"=="/nopause" pause
	exit /b 1
)

set "VERSION=1.3.0"
if exist "%SCRIPT_DIR%VERSION" (
	set /p VERSION=<"%SCRIPT_DIR%VERSION"
) else if exist "%SCRIPT_DIR%..\VERSION" (
	set /p VERSION=<"%SCRIPT_DIR%..\VERSION"
)

for /f "usebackq delims=" %%D in (`powershell -NoProfile -Command "[Environment]::GetFolderPath('MyDocuments')"`) do set "DOCS=%%D"
set "MAYA_DIR=%DOCS%\maya"
set "MOD_DIR=%MAYA_DIR%\modules"
set "USER_DATA_DIR=%MAYA_DIR%\ZionTools_UserData"
if not exist "%MOD_DIR%" mkdir "%MOD_DIR%"
if not exist "%USER_DATA_DIR%" mkdir "%USER_DATA_DIR%"

set "ROOT_FWD=%MODULE_ROOT:\=/%"
(
echo + ZionTools %VERSION% %ROOT_FWD%
echo scripts: ./scripts
echo XBMLANGPATH +:= icons
echo plug-ins: ./plugins
) > "%MOD_DIR%\ZionTools.mod"

if exist "%MOD_DIR%\ZeroTools.mod" (
	del /f /q "%MOD_DIR%\ZeroTools.mod"
	echo Removed legacy module registration: %MOD_DIR%\ZeroTools.mod
)

if exist "%MOD_DIR%\Zion_Tools.mod" (
	findstr /C:"Managed by Zion_Tools-HH-adapter" "%MOD_DIR%\Zion_Tools.mod" >nul 2>&1
	if not errorlevel 1 (
		del /f /q "%MOD_DIR%\Zion_Tools.mod"
		echo Removed standalone ZIP module registration: %MOD_DIR%\Zion_Tools.mod
	)
)

rem 若用户尚未手动绑定外部工具库，且用户目录下已存在完整 LegacyHH，则自动写入默认绑定。
set "LEGACY_DIR=%USER_DATA_DIR%\LegacyHH"
set "HH_CFG=%USER_DATA_DIR%\hh_framework.json"
if not exist "%HH_CFG%" (
	if exist "%LEGACY_DIR%\files\deploy\database.db" (
		if exist "%LEGACY_DIR%\tools" (
			powershell -NoProfile -Command ^
				"$legacy = (Resolve-Path -LiteralPath $env:LEGACY_DIR).Path.Replace('\', '/');" ^
				"$json = ConvertTo-Json @{ root = $legacy } -Compress;" ^
				"[System.IO.File]::WriteAllText($env:HH_CFG, $json, (New-Object System.Text.UTF8Encoding($false)));" ^
				"Write-Host ('Linked LegacyHH: ' + $legacy)"
		)
	)
)

powershell -NoProfile -Command ^
	"$mayaDir = [Environment]::GetFolderPath('MyDocuments') + '\maya';" ^
	"if (Test-Path $mayaDir) {" ^
	"	$prefs = Get-ChildItem -Path $mayaDir -Filter 'userPrefs.mel' -Recurse -Depth 3 -ErrorAction SilentlyContinue;" ^
	"	foreach ($p in $prefs) {" ^
	"		$txt = Get-Content -LiteralPath $p.FullName -Raw -ErrorAction SilentlyContinue;" ^
	"		if ($null -eq $txt) { continue };" ^
	"		$q = [char]34;" ^
	"		$updated = $txt.Replace(' -iv ' + $q + 'SafeModeExecUserSetupScript' + $q + ' 0', ' -iv ' + $q + 'SafeModeExecUserSetupScript' + $q + ' 1').Replace(' -iv ' + $q + 'SafeModeUserSetupHashOption' + $q + ' 0', ' -iv ' + $q + 'SafeModeUserSetupHashOption' + $q + ' 1');" ^
	"		if ($updated -ne $txt) { Set-Content -LiteralPath $p.FullName -Value $updated -NoNewline; Write-Host ('Updated Maya safe mode pref: ' + $p.FullName) }" ^
	"	}" ^
	"}"

echo.
echo Installed: %MOD_DIR%\ZionTools.mod
echo Module version: %VERSION%
echo Module path: %ROOT_FWD%
echo Restart Maya, then open menu "ZionTools".
if /i not "%~1"=="/nopause" pause
