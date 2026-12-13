# Run the AI scenarios against a REAL model through the OpenAI-compatible adapter
# (default: local Ollama). Prereqs: API + mock world running at -Api / -World, NO worker running.
#   powershell -ExecutionPolicy Bypass -File tools\verify_real_llm.ps1 -Model qwen2.5:1.5b
param([string]$Model = "qwen2.5:1.5b", [string]$BaseUrl = "http://127.0.0.1:11434/v1", [string]$ApiKey = "ollama",
      [string]$Only = "1,2,3,4", [string]$Api = "http://127.0.0.1:8080", [string]$World = "http://127.0.0.1:9210")
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
$py = Join-Path $root ".venv\Scripts\python.exe"
$safe = $Model -replace '[^A-Za-z0-9._-]', '_'
$out = Join-Path $root "docs\verification_logs\07_real_llm_$safe.txt"
$env:PYTHONUNBUFFERED = "1"; $env:PYTHONIOENCODING = "utf-8"
$env:MOCK_WORLD_URL = $World
$env:RELAY_AI_PROVIDER = "openai"; $env:RELAY_AI_BASE_URL = $BaseUrl
$env:RELAY_AI_MODEL = $Model; $env:RELAY_AI_API_KEY = $ApiKey
$env:DEMO_WAIT_SECONDS = "180"
"provider=openai-compatible base_url=$BaseUrl model=$Model (no fallback to heuristic); api=$Api world=$World" | Out-File -Encoding utf8 $out
& $py tools\llm_probe.py --base-url $BaseUrl --model $Model --api-key $ApiKey 2>&1 | Out-File -Encoding utf8 -Append $out
$w = Start-Process -FilePath $py -ArgumentList "-m", "app.worker" -PassThru -WindowStyle Hidden -RedirectStandardError (Join-Path $root "worker_llm.log")
Start-Sleep 4
"--- worker startup (provider check) ---" | Out-File -Encoding utf8 -Append $out
Get-Content (Join-Path $root "worker_llm.log") | Select-String "config:|AI provider" | ForEach-Object { $_.Line } | Out-File -Encoding utf8 -Append $out
& $py tools\demo_scenarios.py --api $Api --world $World --only $Only 2>&1 | Out-File -Encoding utf8 -Append $out
"exit=$LASTEXITCODE" | Out-File -Encoding utf8 -Append $out
taskkill /F /T /PID $w.Id | Out-Null
Remove-Item (Join-Path $root "worker_llm.log") -ErrorAction SilentlyContinue
