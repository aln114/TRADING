# Starts the engine with REAL prices from your XTS broker (orders are still PAPER) plus the web UI.
# Run:  powershell -ExecutionPolicy Bypass -File .\start-paper.ps1 -XtsUrl https://<your-broker-xts-host>
param([Parameter(Mandatory = $true)][string]$XtsUrl)
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $here ".venv\Scripts\python.exe"
Start-Process powershell -WorkingDirectory $here -ArgumentList "-NoExit", "-Command", "& '$py' -m webui"
& $py -m scalper --xts-url $XtsUrl
