# Compellio Registry API (DCAP.Web) without Docker, on port 6060.
# Start Ganache first (scripts\start-chain.ps1).
#
# Works on both laptops: pass the folders, or set DCAP_PATH / DCAP_STORAGE once, e.g.
#   .\scripts\start-registry.ps1 -DcapPath D:\code\DCAP.Web -StoragePath D:\code\dcap-data
#
# The key is the public Hardhat/Ganache test key #0 (same as start-chain.ps1): local use only.
param(
  [string]$DcapPath = $(if ($env:DCAP_PATH) { $env:DCAP_PATH } else { "C:\blockjump\DCAP.Web" }),
  [string]$StoragePath = $(if ($env:DCAP_STORAGE) { $env:DCAP_STORAGE } else { "C:\blockjump\data\" })
)

if (-not (Test-Path (Join-Path $DcapPath "*.csproj"))) {
  Write-Error "DCAP.Web not found in '$DcapPath'. Pass -DcapPath or set DCAP_PATH."
  exit 1
}
if (-not (Get-Command dotnet -ErrorAction SilentlyContinue)) {
  Write-Error "The .NET SDK (dotnet) is not installed."
  exit 1
}
try {
  $body = '{"jsonrpc":"2.0","id":1,"method":"eth_chainId","params":[]}'
  Invoke-RestMethod -Uri http://localhost:8545 -Method Post -Body $body -ContentType "application/json" -TimeoutSec 3 | Out-Null
} catch {
  Write-Error "Ganache is not running on port 8545. Start scripts\start-chain.ps1 first."
  exit 1
}
if (-not $StoragePath.EndsWith("\")) { $StoragePath += "\" }
New-Item -ItemType Directory -Force $StoragePath | Out-Null

Write-Host "Registry storage: $StoragePath  (do not keep TARReceipts.csv open in Excel: it locks the file)"

# Drop receipts left over from an earlier chain (same TAR address, different diploma),
# otherwise the Registry serves the old diploma and verification says "altered".
$python = Join-Path $PSScriptRoot "..\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) { $python = "python" }
if (Test-Path (Join-Path $StoragePath "TARReceipts.csv")) {
  & $python (Join-Path $PSScriptRoot "clean_registry.py") $StoragePath
}

Set-Location $DcapPath
$env:DCAP__PrivateKey = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
$env:DCAP__BlockchainUrl = "http://localhost:8545/"
$env:DCAP__BlockchainId = "31337"
$env:DCAP__StoragePath = $StoragePath
$env:ASPNETCORE_ENVIRONMENT = "Development"
$env:DOTNET_ROLL_FORWARD = "Major"
dotnet run --urls http://localhost:6060
