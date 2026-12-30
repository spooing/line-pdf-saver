@echo off
rem Stop the background saver and its cloudflared tunnel
powershell -NoProfile -Command "$p = Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and ($_.CommandLine -like '*line_pdf_saver.py*' -or ($_.Name -eq 'cloudflared.exe' -and $_.CommandLine -like '*--url http://127.0.0.1:*')) }; if ($p) { $p | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }; Write-Host ('Stopped ' + @($p).Count + ' process(es).') } else { Write-Host 'Not running.' }"
pause
