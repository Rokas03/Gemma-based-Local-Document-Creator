param (
    [switch]$PublicLAN,
    [int]$MaxUploadMB = 5
)

$hostIp = "127.0.0.1"

if ($PublicLAN) {
    $hostIp = "0.0.0.0"
    Write-Host "WARNING: Binding to 0.0.0.0. The server is now accessible on your local network." -ForegroundColor Yellow
} else {
    Write-Host "Binding to localhost (127.0.0.1) for secure single-user operation." -ForegroundColor Cyan
    Write-Host "To expose this server to other users on your local network, run this script with the -PublicLAN flag:"
    Write-Host "  .\run.ps1 -PublicLAN"
}

Write-Host "Safe Upload Limit set to ${MaxUploadMB}MB. (Change with -MaxUploadMB <size>)" -ForegroundColor Cyan

Write-Host "Upgrading Python dependencies to their latest versions for maximum security..." -ForegroundColor Green
pip install --upgrade -r requirements.txt

Write-Host "Ensuring Ollama models are installed and up-to-date..." -ForegroundColor Green
ollama pull nomic-embed-text
ollama pull gemma4:12b
ollama pull gemma2:9b

Write-Host "Starting web server..." -ForegroundColor Green
$env:MAX_UPLOAD_MB = $MaxUploadMB
python -m uvicorn app:app --host $hostIp --port 8000
