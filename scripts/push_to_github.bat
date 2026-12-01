@echo off
setlocal
cd /d "%~dp0\.."

echo === Push CouchStream to GitHub ===
where git >nul 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] Git is not installed. Install from https://git-scm.com/download/win
    pause
    exit /b 1
)

if not exist ".git" (
    git init
    git branch -M main
)
git add .
git commit -m "Initial commit: CouchStream self-hosted 2-player cloud gaming" 2>nul

where gh >nul 2>nul
if %errorlevel% equ 0 (
    set /p VIS="Repo visibility (public/private) [private]: "
    if "%VIS%"=="" set VIS=private
    gh repo create couchstream --%VIS% --source=. --remote=origin --push
) else (
    set /p REPO_URL="Paste your empty GitHub repo URL (e.g. https://github.com/user/couchstream.git): "
    git remote remove origin 2>nul
    git remote add origin "%REPO_URL%"
    git push -u origin main
)
pause
