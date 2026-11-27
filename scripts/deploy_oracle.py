"""Deploy BasisOracle to HSK Chain.

    export BASIS_RPC=https://mainnet.hsk.xyz
    export BASIS_PRIVATE_KEY=0x...
    python scripts/deploy_oracle.py

Deployment is deliberately a separate, manual step. The agent itself never holds a
key, so a judge can run the whole thing without risking funds. On success the address
is written to contracts/deployment.json so `python -m basis oracle` can be pointed at
it.
"""

from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, ROOT)


def main() -> int:
    try:
        from web3 import Web3
    except ImportError:
        print("web3 is required for deployment: pip install web3")
        return 1

    rpc = os.environ.get("BASIS_RPC", "https://mainnet.hsk.xyz")
    key = os.environ.get("BASIS_PRIVATE_KEY")
    if not key:
        print("BASIS_PRIVATE_KEY is not set. Nothing was deployed.")
        return 1

    with open(os.path.join(ROOT, "contracts", "BasisOracle.abi.json")) as handle:
        abi = json.load(handle)
    with open(os.path.join(ROOT, "contracts", "BasisOracle.bin")) as handle:
        binary = handle.read().strip()

    w3 = Web3(Web3.HTTPProvider(rpc))
    chain = w3.eth.chain_id
    if chain != 177:
        print(f"refusing to deploy on chain {chain}; expected 177")
        return 1

    account = w3.eth.account.from_key(key)
    print(f"deploying from {account.address} on chain {chain}")
    contract = w3.eth.contract(abi=abi, bytecode=binary)
    tx = contract.constructor().build_transaction({
        "from": account.address,
        "nonce": w3.eth.get_transaction_count(account.address),
        "gas": 1_500_000,
        "gasPrice": w3.eth.gas_price,
        "chainId": chain,
    })
    signed = account.sign_transaction(tx)
    digest = w3.eth.send_raw_transaction(signed.raw_transaction)
    receipt = w3.eth.wait_for_transaction_receipt(digest)
    address = receipt.contractAddress
    print(f"BasisOracle deployed at {address} in block {receipt.blockNumber}")
    out = {"chain_id": chain, "address": address, "block": receipt.blockNumber,
           "tx": digest.hex()}
    with open(os.path.join(ROOT, "contracts", "deployment.json"), "w") as handle:
        json.dump(out, handle, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
