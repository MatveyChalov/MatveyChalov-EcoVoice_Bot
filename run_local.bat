@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "TEXT_MODEL=qwen2.5-7b-instruct-q4_k_m.gguf"
set "VISION_MODEL=Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf"
set "MMPROJ=mmproj-Qwen2.5-VL-3B-Instruct-f16.gguf"

powershell -NoProfile -Command "try { Invoke-WebRequest -Uri 'http://127.0.0.1:8090/api/health' -TimeoutSec 2 -UseBasicParsing | Out-Null; exit 0 } catch { exit 1 }"
if not errorlevel 1 (
    echo Сайт уже запущен: http://127.0.0.1:8090
    start "" http://127.0.0.1:8090
    exit /b 0
)

powershell -NoProfile -Command "try { Invoke-WebRequest -Uri 'http://127.0.0.1:8080/health' -TimeoutSec 2 -UseBasicParsing | Out-Null; exit 0 } catch { exit 1 }"
if not errorlevel 1 echo [текст] сервер уже запущен на 8080
if errorlevel 1 (
    if not exist "%TEXT_MODEL%" (
        echo Не найден файл модели %TEXT_MODEL%
        exit /b 1
    )
    start "llama text" /min "bin\llama-server.exe" -m "%TEXT_MODEL%" --host 127.0.0.1 --port 8080 -c 4096 -t 6
    echo [текст] запускаю сервер 8080
)

powershell -NoProfile -Command "try { Invoke-WebRequest -Uri 'http://127.0.0.1:8081/health' -TimeoutSec 2 -UseBasicParsing | Out-Null; exit 0 } catch { exit 1 }"
if not errorlevel 1 echo [фото] сервер уже запущен на 8081
if errorlevel 1 (
    if not exist "%VISION_MODEL%" (
        echo Не найден файл модели %VISION_MODEL%
        exit /b 1
    )
    if not exist "%MMPROJ%" (
        echo Не найден файл %MMPROJ%
        exit /b 1
    )
    start "llama vision" /min "bin\llama-server.exe" -m "%VISION_MODEL%" --mmproj "%MMPROJ%" --host 127.0.0.1 --port 8081 -c 4096 -t 6
    echo [фото] запускаю сервер 8081
)

echo Жду загрузки моделей...
powershell -NoProfile -Command "$urls='http://127.0.0.1:8080/health','http://127.0.0.1:8081/health'; for ($i=0; $i -lt 180; $i++) { $ok=$true; foreach ($u in $urls) { try { Invoke-WebRequest -Uri $u -TimeoutSec 2 -UseBasicParsing | Out-Null } catch { $ok=$false } }; if ($ok) { exit 0 }; Start-Sleep -Milliseconds 1000 }; exit 1"
if errorlevel 1 (
    echo Модели не поднялись за 3 минуты. Проверьте окна llama text и llama vision.
    exit /b 1
)
echo Модели готовы.

start "EcoVoice Bot" /min ".venv\Scripts\python.exe" bot.py
echo [бот] запущен в отдельном окне

set "WEB_OPEN_BROWSER=1"
.venv\Scripts\python.exe web_app.py
