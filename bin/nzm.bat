@echo off
chcp 65001 >nul
setlocal
for %%I in ("%~dp0..") do set "NZM_ROOT=%%~fI"
if exist "%NZM_ROOT%\dist\nzm.exe" (
  "%NZM_ROOT%\dist\nzm.exe" %*
) else (
  "%NZM_ROOT%\target\release\nzm.exe" %*
)
