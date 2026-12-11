@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY="
if exist "C:\Users\UNION\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" set "PY=C:\Users\UNION\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if not defined PY (
  python -c "import sys" >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo 找不到可用的 Python 3.8+，请先安装，或把本文件里的路径改成你机器上的 python.exe
  pause
  exit /b 1
)
echo 正在启动本地服务，浏览器会自动打开...
echo 手机访问：同一 WiFi 下打开 http://本机IP:8080/mobile.html
echo 数据不是当天的会自动更新，已经更过就直接打开。
"%PY%" serve.py --open
pause
