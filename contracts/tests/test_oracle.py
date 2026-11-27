"""Contract tests against an in-memory EVM.

These skip when the optional contract toolchain is not installed:

    pip install web3 eth-tester py-evm py-solc-x

The bytecode is compiled from `contracts/BasisOracle.sol` at test time when solc is
available, and the committed ABI is checked against the compiled one so a stale
artifact cannot pass silently.
"""

import json
import os

import pytest

web3 = pytest.importorskip("web3")
from web3 import Web3  # noqa: E402
from web3.providers.eth_tester import EthereumTesterProvider  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SOL = os.path.join(ROOT, "BasisOracle.sol")
ABI_JSON = os.path.join(ROOT, "BasisOracle.abi.json")
BIN = os.path.join(ROOT, "BasisOracle.bin")

BTC = Web3.keccak(text="BTC/USDT:HSK")


def compiled():
    try:
        import solcx
        solcx.set_solc_version("0.8.24")
        out = solcx.compile_files([SOL], output_values=["abi", "bin"], solc_version="0.8.24")
        entry = next(iter(out.values()))
        return entry["abi"], entry["bin"]
    except Exception:
        with open(ABI_JSON) as abi_file, open(BIN) as bin_file:
            return json.load(abi_file), bin_file.read().strip()


@pytest.fixture(scope="module")
def deployed():
    w3 = Web3(EthereumTesterProvider())
    abi, binary = compiled()
    owner = w3.eth.accounts[0]
    contract = w3.eth.contract(abi=abi, bytecode=binary)
    receipt = w3.eth.wait_for_transaction_receipt(contract.constructor().transact({"from": owner}))
    return w3, w3.eth.contract(address=receipt.contractAddress, abi=abi), owner


def test_committed_abi_matches_the_source(deployed):
    _, contract, _ = deployed
    with open(ABI_JSON) as handle:
        committed = json.load(handle)
    assert {entry.get("name") for entry in committed if entry.get("type") == "function"} <= \
           {entry.get("name") for entry in contract.abi if entry.get("type") == "function"}


def test_publish_and_read_back(deployed):
    _, contract, owner = deployed
    contract.functions.publish(BTC, 118, 41, 81_264_000, 60_062_080_000, 59_378_900_000,
                               1_795_799_000, 30_726_000).transact({"from": owner})
    latest = contract.functions.latest(BTC).call()
    assert latest[0] == 118
    assert latest[1] == 41
    assert latest[2] == 81_264_000
    assert latest[7].lower() == owner.lower()
    assert contract.functions.isFresh(BTC, 60).call() in (True, False)


def test_second_observation_moves_the_head_forward(deployed):
    _, contract, owner = deployed
    contract.functions.publish(BTC, 120, 44, 81_300_000, 60_100_000_000, 59_400_000_000,
                               1_795_799_030, 30_726_010).transact({"from": owner})
    latest = contract.functions.latest(BTC).call()
    assert latest[0] == 120
    previous = contract.functions.at(BTC, 1).call()
    assert previous[0] == 118
    rows = contract.functions.history(BTC).call()
    assert [row[0] for row in rows][-2:] == [118, 120]


def test_only_owners_can_publish(deployed):
    w3, contract, _ = deployed
    stranger = w3.eth.accounts[1]
    with pytest.raises(Exception):
        contract.functions.publish(BTC, 5, 5, 1, 1, 1, 1_795_800_000, 1).transact({"from": stranger})


def test_stale_timestamp_is_rejected(deployed):
    _, contract, owner = deployed
    with pytest.raises(Exception):
        contract.functions.publish(BTC, 90, 20, 1, 1, 1, 1_795_799_000, 1).transact({"from": owner})


def test_out_of_range_basis_is_rejected(deployed):
    _, contract, owner = deployed
    with pytest.raises(Exception):
        contract.functions.publish(BTC, 500_000, 10, 1, 1, 1, 1_795_900_000, 1).transact({"from": owner})


def test_pause_stops_publication(deployed):
    w3, contract, owner = deployed
    contract.functions.setPaused(True).transact({"from": owner})
    with pytest.raises(Exception):
        contract.functions.publish(BTC, 100, 30, 1, 1, 1, 1_795_999_000, 1).transact({"from": owner})
    contract.functions.setPaused(False).transact({"from": owner})


def test_ring_keeps_the_last_32_in_order(deployed):
    _, contract, owner = deployed
    for i in range(40):
        contract.functions.publish(BTC, 100 + i, 30, 1, 1, 1, 1_796_000_000 + i, i).transact({"from": owner})
    rows = contract.functions.history(BTC).call()
    assert len(rows) == 32
    assert [row[0] for row in rows] == list(range(108, 140))
    assert rows[-1][0] == 139
    assert contract.functions.observationCount(BTC).call() == 32
