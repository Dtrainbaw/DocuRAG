"""Download revision-pinned ONNX artifacts, verify bytes and publish atomically."""
import argparse
import hashlib
import json
import shutil
from pathlib import Path
from urllib.request import urlopen

REVISIONS = {"dense":("bge-small-zh-v1.5","75c43b069aac4d136ba6bc1122f995fedcfd2781"),
             "rerank":("bge-reranker-base","280bcc27a84e0b898c251e06fddb25171bd9b101")}


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def fetch(host):
    expected=json.loads(Path("data/model-hashes.json").read_text())
    for kind,(model,rev) in REVISIONS.items():
        for target,remote in (("tokenizer.json","tokenizer.json"),("model.onnx","onnx/model_quantized.onnx")):
            path=Path("models",kind,target)
            path.parent.mkdir(parents=True,exist_ok=True)
            if path.is_file() and checksum(path)==expected[path.as_posix()]:
                continue
            tmp=path.with_suffix(".part")
            with urlopen(f"{host}/Xenova/{model}/resolve/{rev}/{remote}",timeout=180) as src,tmp.open("wb") as dst:
                shutil.copyfileobj(src,dst)
            if checksum(tmp)!=expected[path.as_posix()]:
                raise ValueError(f"checksum mismatch for {path}")
            tmp.replace(path)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--host",default="https://huggingface.co")
    fetch(parser.parse_args().host.rstrip("/"))

