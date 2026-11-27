@echo off
rem ai-kb MCP launcher
rem
rem Locates a Python interpreter and starts kb_mcp.py, so the host plugin config
rem never needs a hard-coded interpreter path.
rem
rem Optional local config (never commit): env.cmd next to this file, e.g.
rem   set "AI_KB_HOME=D:\somewhere\ai-kb"
rem   set "AI_KB_MIRROR=E:\ai-kb-mirror"
rem   set "AI_KB_PYTHON=C:\Python313\python.exe"
setlocal enabledelayedexpansion

if exist "%~dp0env.cmd" call "%~dp0env.cmd"

if not defined AI_KB_HOME set "AI_KB_HOME=%~dp0"

set "PY="

rem 1) explicit override
if defined AI_KB_PYTHON if exist "%AI_KB_PYTHON%" set "PY=%AI_KB_PYTHON%"

rem 2) known install locations (newest first)
if not defined PY for %%V in (314 313 312 311 310) do (
    if not defined PY (
        for %%D in (
            "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
            "%ProgramFiles%\Python%%V\python.exe"
            "C:\Python%%V\python.exe"
        ) do (
            if not defined PY if exist "%%~D" set "PY=%%~D"
        )
    )
)

rem 3) PATH
if not defined PY for /f "delims=" %%i in ('where python 2^>nul') do (
    if not defined PY set "PY=%%i"
)

rem 4) py launcher
if not defined PY for /f "delims=" %%i in ('where py 2^>nul') do (
    if not defined PY set "PY=%%i"
)

if not defined PY (
    echo [ai-kb] ERROR: no python interpreter found. Set AI_KB_PYTHON. 1>&2
    exit /b 1
)

rem verify the interpreter is usable
"!PY!" -c "import sqlite3" >nul 2>&1
if errorlevel 1 (
    echo [ai-kb] ERROR: interpreter "!PY!" cannot import sqlite3 1>&2
    exit /b 1
)

"!PY!" "%AI_KB_HOME%\kb_mcp.py"
exit /b %ERRORLEVEL%
