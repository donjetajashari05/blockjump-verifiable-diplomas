# Local blockchain (Ganache) on port 8545, chain id 31337.
#
# The chain is saved to data\chain (git-ignored), so stopping and starting Ganache keeps
# every TAR contract. Without it, a restarted chain deploys new TARs at the same addresses
# as old ones, and the Registry's TARReceipts.csv then holds two TARs with the same id.
# Start from an empty chain:  .\scripts\start-chain.ps1 -Fresh
# (then also empty the Registry's storage folder, e.g. C:\blockjump\data)
#
# The key below is the well-known public test key of Hardhat/Ganache account #0.
# It holds no real funds and is for local use only: never use it on a real network.
param([switch]$Fresh)

$db = Join-Path $PSScriptRoot "..\data\chain"
if ($Fresh -and (Test-Path $db)) { Remove-Item -Recurse -Force $db }
New-Item -ItemType Directory -Force $db | Out-Null

npx ganache --chain.chainId 31337 --port 8545 --server.host 0.0.0.0 `
  --database.dbPath $db `
  --wallet.accounts "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80,1000000000000000000000"
