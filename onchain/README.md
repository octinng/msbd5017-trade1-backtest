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
scripts/deploy-registry.ts     deploy and print address, tx, gas
scripts/register-digest.ts     register the manifest digest in a deployed registry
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

Local simulated chain, Hardhat 3.18.1, solc 0.8.34:

| Operation | Gas |
| --- | --- |
| Deploy `DigestRegistry` | 700,552 |
| `register` (one digest) | 93,962 |
| Calldata anchor (Sepolia, measured) | 17,048 |

Registering costs 5.51x the calldata anchor; deployment adds a one-time 700,552 gas.
The registry buys queryable state and an enforcing contract, not lower cost.

## Sepolia deployment

The contract is not deployed yet. The interim commitment is the calldata transaction
above, and `manifest.py --tx <hash>` verifies against it. Deploying the registry is a
separate step that needs an explicitly authorized transaction:

```shell
npx hardhat keystore set SEPOLIA_RPC_URL
npx hardhat keystore set SEPOLIA_PRIVATE_KEY
npx hardhat run scripts/deploy-registry.ts --network sepolia
```

Then register and query:

```shell
REGISTRY_ADDRESS=0x... npx hardhat run scripts/register-digest.ts --network sepolia
python query_registry.py --address 0x...
```

Keys are read from the Hardhat keystore or the environment at run time and are never
stored in this repository. `query_registry.py` only performs `eth_call` reads and
needs `SEPOLIA_RPC_URL` (defaults to a public Sepolia endpoint).
