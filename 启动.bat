@echo off
chcp 65001 >nul
title SecurePassGen - 安全密码管理套件
cd /d "%~dp0"
if exist "dist\SecurePassGen.exe" (
    start "" "dist\SecurePassGen.exe"
) else (
    python main.py
    if errorlevel 1 pause
)
