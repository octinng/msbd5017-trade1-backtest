# -*- coding: utf-8 -*-
"""Fail-closed, read-only verification of the Merkle root commitment.

Rebuilds the 64-leaf tree from the frozen manifest, checks every local proof,
then verifies the Sepolia deployment: registerRoot calldata, RootRegistered
event, runtime bytecode, getRoot state, and on-chain verifyInclusion for all
64 leaves. No private key, no transaction, no file writes.
"""

import json
import os
import sys
from pathlib import Path

from eth_abi import decode as abi_decode
from eth_abi import encode as abi_encode
from eth_utils import keccak

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(HERE))

import merkle
from anchor_sepolia import SEPOLIA_CHAIN_ID, chain_id, rpc_call
from verify_commitments import DEFAULT_ENDPOINTS, Checker, int_hex, selector

RECEIPT_PATH = HERE / "deployments" / "sepolia-merkle.json"
ARTIFACT_PATH = HERE / "artifacts" / "contracts" / "MerkleRegistry.sol" / "MerkleRegistry.json"
EVENT_TOPIC = "0x" + keccak(text="RootRegistered(bytes32,address,uint256,string,uint64)").hex()


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def verify_local(check: Checker) -> dict:
    manifest = merkle.load_manifest()
    leaves = merkle.collect_leaves(manifest)
    levels = merkle.build_levels(leaves)
    tree = merkle.load_tree()
    check.ok(tree["root"] == levels[-1][0], "树根可从 manifest 重建", tree["root"])
    check.ok(tree["leaves"] == leaves and tree["levels"] == levels, "树文件与重建结果逐层一致")
    check.ok(tree["leaf_count"] == 64 and tree["depth"] == 6, "64 叶 / 深度 6")
    failures = 0
    for leaf in leaves:
        path = merkle.PROOF_DIR / f"{leaf['run_id']}.proof.json"
        if not path.is_file() or not merkle.verify_one(tree, leaf["run_id"], path):
            failures += 1
            check.ok(False, "本地证明", leaf["run_id"])
    check.ok(failures == 0, "64 份磁盘证明全部通过", f"{64 - failures}/64")
    return tree


def choose_endpoint(check: Checker, record: dict) -> str | None:
    urls = []
    env = os.environ.get("SEPOLIA_RPC_URL", "").strip()
    if env:
        urls.append(env)
    urls.extend(DEFAULT_ENDPOINTS)
    for url in dict.fromkeys(urls):
        try:
            if chain_id(url) != SEPOLIA_CHAIN_ID:
                continue
            tx = rpc_call(url, "eth_getTransactionByHash", [record["register"]["tx"]])
            if tx is not None:
                print(f"  信息    RPC {url}")
                return url
        except Exception:
            continue
    check.ok(False, "至少一个 Sepolia 端点可查到登记交易")
    return None


def verify_chain(check: Checker, url: str, tree: dict, record: dict) -> None:
    address = record["address"]
    artifact = load_json(ARTIFACT_PATH)

    deploy_tx = rpc_call(url, "eth_getTransactionByHash", [record["deploy"]["tx"]])
    check.ok(deploy_tx is not None and deploy_tx.get("to") is None, "部署交易是合约创建")
    register_tx = rpc_call(url, "eth_getTransactionByHash", [record["register"]["tx"]])
    check.ok(
        register_tx is not None and str(register_tx.get("to", "")).lower() == address.lower(),
        "登记交易发往 MerkleRegistry 地址",
    )
    register_receipt = rpc_call(url, "eth_getTransactionReceipt", [record["register"]["tx"]])
    check.ok(int_hex(register_receipt["status"]) == 1, "登记交易 status=1")
    check.ok(
        int_hex(register_receipt["blockNumber"]) == record["register"]["block_number"],
        "登记区块号与回执一致",
    )
    check.ok(
        int_hex(register_receipt["gasUsed"]) == record["register"]["gas_used"],
        "登记 gas 与回执一致",
        str(record["register"]["gas_used"]),
    )

    calldata = bytes.fromhex(register_tx["input"][2:])
    check.ok(
        calldata[:4] == keccak(text="registerRoot(bytes32,uint256,string)")[:4],
        "登记 calldata selector 是 registerRoot(bytes32,uint256,string)",
    )
    root_arg, count_arg, label_arg = abi_decode(
        ["bytes32", "uint256", "string"], calldata[4:]
    )
    check.ok(root_arg.hex() == tree["root"] == record["root"], "calldata 树根 = 本地重建 = 回执")
    check.ok(count_arg == 64, "calldata leafCount=64")
    check.ok(label_arg == record["label"] == tree["label"], "calldata 标签", label_arg)

    events = [
        log
        for log in register_receipt.get("logs", [])
        if str(log.get("address", "")).lower() == address.lower()
        and log.get("topics")
        and str(log["topics"][0]).lower() == EVENT_TOPIC
    ]
    if check.ok(len(events) == 1, "登记交易恰好发出一个 RootRegistered 事件", str(len(events))):
        event = events[0]
        check.ok(str(event["topics"][1]).lower() == "0x" + tree["root"], "事件 root")
        check.ok(
            "0x" + str(event["topics"][2])[-40:].lower() == record["deployer"].lower(),
            "事件 registrant",
        )
        count_ev, label_ev, timestamp_ev = abi_decode(
            ["uint256", "string", "uint64"], bytes.fromhex(str(event["data"])[2:])
        )
        check.ok(count_ev == 64 and label_ev == record["label"], "事件 leafCount 与 label")
        check.ok(timestamp_ev == record["block_timestamp"], "事件 timestamp")

    code_hex = rpc_call(url, "eth_getCode", [address, "latest"])
    check.ok(
        code_hex.lower() == str(artifact["deployedBytecode"]).lower(),
        "链上 runtime code 等于编译产物 deployedBytecode",
    )
    print(f"  信息    runtime {len(bytes.fromhex(code_hex[2:]))} bytes")

    root_key = bytes.fromhex(tree["root"])
    output = rpc_call(url, "eth_call", [
        {"to": address, "data": selector("rootExists(bytes32)") + root_key.hex()}, "latest",
    ])
    check.ok(int_hex(output) == 1, "rootExists(root) 为 true")

    output = rpc_call(url, "eth_call", [
        {"to": address, "data": selector("getRoot(bytes32)") + root_key.hex()}, "latest",
    ])
    (entry,) = abi_decode(["(uint64,uint64,address,uint256,string)"], bytes.fromhex(output[2:]))
    timestamp, block_number, registrant, leaf_count, label = entry
    check.ok(timestamp == record["block_timestamp"], "getRoot.timestamp")
    check.ok(block_number == record["register"]["block_number"], "getRoot.blockNumber")
    check.ok(registrant.lower() == record["deployer"].lower(), "getRoot.registrant", registrant)
    check.ok(leaf_count == 64 and label == record["label"], "getRoot.leafCount 与 label")

    passed = 0
    for leaf in tree["leaves"]:
        proof_payload = load_json(merkle.PROOF_DIR / f"{leaf['run_id']}.proof.json")
        data = selector("verifyInclusion(bytes32,bytes32,bytes32[],uint256)") + abi_encode(
            ["bytes32", "bytes32", "bytes32[]", "uint256"],
            [
                root_key,
                bytes.fromhex(proof_payload["leaf"]),
                [bytes.fromhex(h) for h in proof_payload["proof"]],
                proof_payload["index"],
            ],
        ).hex()
        output = rpc_call(url, "eth_call", [{"to": address, "data": data}, "latest"])
        if int_hex(output) == 1:
            passed += 1
        else:
            check.ok(False, "链上 verifyInclusion", leaf["run_id"])
    check.ok(passed == 64, "链上 verifyInclusion 全部通过", f"{passed}/64")


def main() -> int:
    check = Checker()
    print("== 本地 Merkle 树 ==")
    tree = verify_local(check)
    if check.problems:
        print("\n本地树不成立，未进行任何链上读取。")
        return 1
    if not RECEIPT_PATH.is_file():
        print("\n尚未部署：onchain/deployments/sepolia-merkle.json 不存在。")
        print("部署命令（需签名）：cd onchain && npx hardhat run scripts/deploy-merkle-registry.ts --network sepolia")
        return 0
    record = load_json(RECEIPT_PATH)

    print("== 链上承诺 ==")
    url = choose_endpoint(check, record)
    if url is None:
        print(f"\n核对失败：{len(check.problems)} 项不一致")
        return 1
    verify_chain(check, url, tree, record)

    digest_receipt = HERE / "deployments" / "sepolia.json"
    if digest_receipt.is_file():
        digest_gas = load_json(digest_receipt)["register"]["gas_used"]
        merkle_gas = record["register"]["gas_used"]
        print(f"  信息    登记 gas：DigestRegistry {digest_gas} vs MerkleRegistry {merkle_gas}"
              f"（{merkle_gas / digest_gas:.2f} 倍，换来 64 份逐条证明）")

    if check.problems:
        print()
        print(f"核对失败：{len(check.problems)} 项不一致")
        for line in check.problems:
            print(f"  {line}")
        return 1
    print()
    print(f"Merkle 承诺核对通过  root {tree['root']}  仅只读 RPC 查询，未发送交易")
    return 0


if __name__ == "__main__":
    sys.exit(main())