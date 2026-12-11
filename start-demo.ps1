# Starts the engine with SIMULATED prices plus the web UI (paper mode only).
# Run:  powershell -ExecutionPolicy Bypass -File .\start-demo.ps1
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $here ".venv\Scripts\python.exe"
Start-Process powershell -WorkingDirectory $here -ArgumentList "-NoExit", "-Command", "& '$py' -m webui"
& $py -m scalper --demo
