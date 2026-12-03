@echo off
rem Naver blog semi-auto posting launcher: allows this run only, does not change the PowerShell execution policy
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0post.ps1" %*
