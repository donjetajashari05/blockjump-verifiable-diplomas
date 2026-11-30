# Local blockchain (Ganache) on port 8545 – public test key, local use only
npm config set cache D:\npm-cache
npx ganache --chain.chainId 31337 --port 8545 --wallet.accounts "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80,1000000000000000000000"
