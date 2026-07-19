@echo off
chcp 936 >nul
echo ========================================
echo   电子兵棋推演平台
echo ========================================
echo.
echo   [1] 启动游戏端
echo   [2] 启动编辑器
echo   [3] 两者都启动
echo.
set /p choice=请选择 [1/2/3]:

if "%choice%"=="1" (
    python run.py
) else if "%choice%"=="2" (
    python run_editor.py
) else if "%choice%"=="3" (
    echo.
    echo   正在后台启动游戏端...
    start "" /B python run.py
    timeout /t 2 >nul
    echo   正在启动编辑器端...
    python run_editor.py
) else (
    echo   无效选择，默认启动游戏端
    python run.py
)
pause
