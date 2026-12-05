@echo off
chcp 65001 >nul
REM Getseat 打包脚本：构建产物全部落在项目内，不写 C 盘
cd /d "%~dp0"

if exist tmp rmdir /s /q tmp
mkdir tmp
set "TMP=%~dp0tmp"
set "TEMP=%~dp0tmp"

if exist build rmdir /s /q build
if exist _out rmdir /s /q _out

python -m PyInstaller --onedir --noconsole --name Getseat ^
  --contents-directory stable ^
  --icon "%~dp0app\web\icon.ico" ^
  --workpath "%~dp0build" ^
  --distpath "%~dp0_out" ^
  --specpath "%~dp0build" ^
  --add-data "%~dp0app\web;web" ^
  run.py

if errorlevel 1 (
  echo.
  echo ====== 打包失败，请检查上方报错 ======
  pause
  exit /b 1
)

if exist stable rmdir /s /q stable
robocopy "_out\Getseat\stable" "stable" /MIR /NFL /NDL /NJH /NJS /NP >nul
copy /Y "_out\Getseat\Getseat.exe" "." >nul
rmdir /s /q _out
rmdir /s /q tmp

echo.
echo ====== 打包完成 ======
echo 产物：%~dp0Getseat.exe
echo 依赖：%~dp0stable\
pause
