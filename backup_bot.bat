@echo off
setlocal enabledelayedexpansion

:: ==============================================================
:: backup_bot.bat — Backup completo do Trader Bot
:: TRADER_BOT/backup_bot.bat
:: ==============================================================

:: 1. Definir pastas
set "SOURCE_DIR=%~dp0"
set "BACKUP_ROOT=%SOURCE_DIR%backups"
set "TIMESTAMP=%date:~-4%%date:~3,2%%date:~0,2%_%time:~0,2%%time:~3,2%"
set "TIMESTAMP=%TIMESTAMP: =0%"
set "DEST_DIR=%BACKUP_ROOT%\backup_%TIMESTAMP%"

echo.
echo ==================================================
echo   TRADER BOT — BACKUP SEGURO
echo   Destino: %DEST_DIR%
echo ==================================================
echo.

if not exist "%BACKUP_ROOT%" mkdir "%BACKUP_ROOT%"
mkdir "%DEST_DIR%"

:: 2. Pastas principais do projeto
echo [1/6] Copiando app/ (dashboard, bot, database, security)...
xcopy /s /i /y "%SOURCE_DIR%app" "%DEST_DIR%\app" >nul
if errorlevel 1 (echo    ERRO ao copiar app/) else echo    OK

echo [2/6] Copiando static/ (CSS, JS, imagens)...
xcopy /s /i /y "%SOURCE_DIR%static" "%DEST_DIR%\static" >nul
if errorlevel 1 (echo    ERRO ao copiar static/) else echo    OK

echo [3/6] Copiando logs/ ...
if exist "%SOURCE_DIR%logs" (
    xcopy /s /i /y "%SOURCE_DIR%logs" "%DEST_DIR%\logs" >nul
    if errorlevel 1 (echo    ERRO ao copiar logs/) else echo    OK
) else echo    logs/ nao encontrado - ignorado

:: 3. Arquivos de configuração e raiz
echo [4/6] Copiando arquivos de configuracao...

set FILES_OK=0
set FILES_SKIP=0

for %%F in (
    .env
    .env.example
    .secret_key
    run.py
    stop.py
    requirements_dashboard.txt
    requirements.txt
    logo.png
    backup_bot.bat
    backup_bot.sh
    fix_admin.py
) do (
    if exist "%SOURCE_DIR%%%F" (
        copy /y "%SOURCE_DIR%%%F" "%DEST_DIR%\%%F" >nul
        set /a FILES_OK+=1
    ) else (
        set /a FILES_SKIP+=1
    )
)
echo    OK ^(!FILES_OK! arquivos, !FILES_SKIP! nao encontrados^)

:: 4. Banco de dados — copia separada com nome datado (mais seguro)
echo [5/6] Copiando banco de dados...
if exist "%SOURCE_DIR%app\database\trading_bot.db" (
    copy /y "%SOURCE_DIR%app\database\trading_bot.db" "%DEST_DIR%\trading_bot_%TIMESTAMP%.db" >nul
    if errorlevel 1 (echo    ERRO ao copiar banco) else echo    OK ^(trading_bot_%TIMESTAMP%.db^)
) else (
    echo    AVISO: trading_bot.db nao encontrado
)

:: 5. Verifica integridade do backup
echo [6/6] Verificando integridade...
set TOTAL=0
for /r "%DEST_DIR%" %%F in (*) do set /a TOTAL+=1
echo    !TOTAL! arquivos copiados no total

:: 6. Remove backups antigos (mantém os 10 mais recentes)
echo.
echo Limpando backups antigos ^(mantendo os 10 mais recentes^)...
set COUNT=0
for /f "delims=" %%D in ('dir /b /o-d /ad "%BACKUP_ROOT%\backup_*" 2^>nul') do (
    set /a COUNT+=1
    if !COUNT! gtr 10 (
        echo    Removendo: %%D
        rd /s /q "%BACKUP_ROOT%\%%D"
    )
)
if %COUNT% leq 10 echo    Nenhum backup antigo removido ^(%COUNT% backups no total^)

:: 7. Finalização
echo.
echo ==================================================
echo   BACKUP CONCLUIDO COM SUCESSO!
echo   Local: %DEST_DIR%
echo ==================================================
echo.
pause
