# On-chain commitment layer

A minimal Solidity registry that stores 32-byte commitments (SHA-256 digests of the
back-test manifest) in contract state instead of leaving them in transaction calldata.

## What it adds

The interim anchor publishes the manifest digest as calldata in a zero-value
transaction (`0x0cbdbe4813ef47cddf95348f9535d431a8874fb768145193edd1a45c56ab6cfd`,
block 12124523). The digest is retrievable from the transaction input, but nothing
on-chain lets a reader ask "is this digest committed?" without replaying history.

`DigestRegistry` turns the commitment into queryable state and an event:

- `register(bytes32 digest, string label)` stores the digest once with the registrant,
  block number and timestamp, and emits `DigestRegistered`.
- `exists(bytes32 digest)` and `get(bytes32 digest)` answer the lookup directly.
- No owner, no fees, no upgrade path. A digest cannot be overwritten or removed, and
  a duplicate registration reverts with `AlreadyRegistered`.

## Layout

```
contracts/DigestRegistry.sol   contract
test/DigestRegistry.ts         Hardhat + mocha tests (local simulated chain only)
scripts/deploy-and-register.ts deploy, register the manifest digest, write the receipt
scripts/deploy-registry.ts     deploy only
scripts/register-digest.ts     register in an existing registry
scripts/gas-comparison.ts      deploy + register gas against the calldata anchor
abi/DigestRegistry.json        ABI used by the Python verifier
query_registry.py              read-only lookup against Sepolia
```

## Tests

```shell
cd onchain
npm install
npx hardhat test
npx hardhat run scripts/gas-comparison.ts
```

`test/DigestRegistry.ts` reads `../results/manifest_v1.sha256` and
`../results/anchors/manifest_v1.anchor.json`, so the digest exercised by the tests is
the same one already committed on Sepolia.

## Measured gas

Sepolia, 2026-11-13 (transactions listed below):

| Operation | Gas |
| --- | --- |
| Deploy `DigestRegistry` | 4,845,716 |
| `register` (one digest) | 352,022 |
| Calldata anchor (2026-11-12) | 17,048 |

Registering costs 20.6x the calldata anchor, and deployment is a one-time 4.8M gas
transaction. The local simulated chain reports 700,552 and 93,962 for the same
bytecode; Sepolia's current fork prices state creation far above that schedule, so the
on-chain values are the ones that were actually paid.

## Sepolia deployment

Deployed and registered on 2026-11-13:

- contract `0x139D8d14bFCFe5895cde818d0693bD946BaF3F0E`
- deploy tx `0xac8adf3df1d09730cccf024bc767548827108a84037185c78838ef3260cad33b`, block 12125187
- register tx `0x171978015c652e279de779381706bb703f8f52d7841f479f4d6e44998e9e1477`, block 12125188
- receipt `onchain/deployments/sepolia.json`

The registered digest `8531dd81...5692` is the same manifest digest committed by the
calldata anchor in `results/anchors/manifest_v1.anchor.json`. Redeploying spends two
new transactions and must be authorized explicitly:

```shell
# both variables are read at run time; nothing is written to the repository
export SEPOLIA_RPC_URL=https://ethereum-sepolia-rpc.publicnode.com
read -s -p "SEPOLIA_PRIVATE_KEY: " SEPOLIA_PRIVATE_KEY && echo && export SEPOLIA_PRIVATE_KEY

npx hardhat run scripts/deploy-and-register.ts --network sepolia
```

The script refuses to run if the chain is not Sepolia or if
`onchain/deployments/sepolia.json` already exists, then deploys, registers the manifest
digest from `results/manifest_v1.sha256`, and writes the receipt with both transactions,
block numbers and gas.

`deploy-registry.ts` and `register-digest.ts` remain available for deploying and
registering as separate steps.

Verify the result without sending anything:

```shell
python query_registry.py                 # address is read from deployments/sepolia.json
python query_registry.py --address 0x... # explicit address
```

Keys are read from the Hardhat keystore or the environment at run time and are never
stored in this repository. `query_registry.py` only performs `eth_call` reads and
needs `SEPOLIA_RPC_URL` (defaults to a public Sepolia endpoint).
