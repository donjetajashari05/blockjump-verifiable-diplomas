# Compellio Registry API (DCAP.Web) without Docker, on port 6060
cd C:\blockjump\DCAP.Web
$env:DCAP__PrivateKey="0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
$env:DCAP__BlockchainUrl="http://localhost:8545/"
$env:DCAP__BlockchainId="31337"
$env:DCAP__StoragePath="C:\blockjump\data\"
$env:ASPNETCORE_ENVIRONMENT="Development"
$env:DOTNET_ROLL_FORWARD="Major"
dotnet run --urls http://localhost:6060