@echo off
setlocal EnableExtensions DisableDelayedExpansion
title PointAtlas - Offline Demo
pushd "%~dp0" || goto fail
if exist "runtime\python.exe" (
  "runtime\python.exe" -B -X utf8 "tools\launch_experience.py"
  goto done
)
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -B -X utf8 "tools\launch_experience.py"
  goto done
)
where py.exe >nul 2>&1
if not errorlevel 1 (
  py -3 -B -X utf8 "tools\launch_experience.py"
  goto done
)
where python.exe >nul 2>&1
if errorlevel 1 goto fail
python -B -X utf8 "tools\launch_experience.py"
:done
if errorlevel 1 goto fail
popd
exit /b 0
:fail
echo Please extract the entire ZIP first. Use the Windows x64 offline ZIP for a bundled runtime.
echo Offline video: frontend\home\demo\pointatlas.mp4
if exist "frontend\home\demo\pointatlas.mp4" start "" "frontend\home\demo\pointatlas.mp4"
pause
exit /b 1
