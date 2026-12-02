import json
import os
import re
import threading
from collections import defaultdict
from pathlib import Path
from time import perf_counter

import numpy as np
import onnxruntime as ort
from qdrant_client import QdrantClient, models
from rank_bm25 import BM25Plus
from tokenizers import Tokenizer

from .ingestion import chunks


def terms(text):
    words = []
    for unit in re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]+", text.lower()):
        if unit[0].isascii():
            words.append(unit)
        else:
            words.extend(unit)
            words.extend(unit[i:i+2] for i in range(len(unit)-1))
    return words


class Encoder:
    def __init__(self, folder):
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.enable_truncation(512)
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("<pad>") or 0)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 4
        self.session = ort.InferenceSession(str(folder / "model.onnx"), opts,
                                            providers=["CPUExecutionProvider"])

    def run(self, items, pairs=False):
        values = []
        for start in range(0, len(items), 8):
            batch = self.tokenizer.encode_batch(items[start:start+8])
            inputs = {"input_ids": [v.ids for v in batch],
                      "attention_mask": [v.attention_mask for v in batch],
                      "token_type_ids": [v.type_ids for v in batch]}
            feed = {i.name: np.asarray(inputs[i.name], dtype=np.int64)
                    for i in self.session.get_inputs()}
            out = self.session.run(None, feed)[0]
            if pairs:
                values.extend(out.reshape(-1).tolist())
            else:
                vectors = out[:, 0, :]
                values.extend((vectors / np.linalg.norm(vectors, axis=1, keepdims=True)).tolist())
        return values


class Store:
    """One process owns a persistent snapshot and two derived read indexes."""
    def __init__(self, folder, model_dir="models"):
        self.folder = Path(folder)
        self.folder.mkdir(exist_ok=True, parents=True)
        self.path = self.folder / "snapshot.json"
        self.lock = threading.RLock()
        self.models = {}
        self.model_dir = Path(model_dir)
        self.records = json.loads(self.path.read_text("utf8")) if self.path.exists() else []
        self.vector, self.sparse = self.index(self.records)

    def encoder(self, name):
        if name not in self.models:
            self.models[name] = Encoder(self.model_dir / name)
        return self.models[name]

    @staticmethod
    def index(records):
        db = QdrantClient(":memory:")
        sparse = None
        if records:
            db.create_collection("chunks", vectors_config=models.VectorParams(
                size=len(records[0]["vector"]), distance=models.Distance.COSINE))
            db.upload_collection("chunks", vectors=[r["vector"] for r in records],
                                 payload=[{"chunk_id": r["chunk_id"]} for r in records],
                                 ids=range(len(records)))
            sparse = BM25Plus([terms(r["content"]) or [""] for r in records], delta=0)
        return db, sparse

    def replace(self, records):
        vector, sparse = self.index(records)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(records, ensure_ascii=False), encoding="utf8")
        os.replace(tmp, self.path)
        old = self.vector
        self.records, self.vector, self.sparse = records, vector, sparse
        old.close()

    def put(self, name, raw, strategy="section", size=420, overlap=50):
        rows = chunks(name, raw, strategy, size, overlap)
        with self.lock:
            prior = [r for r in self.records if r["source"] == name]
            duplicate = bool(prior and prior[0]["document_version"] == rows[0]["document_version"])
            if not duplicate:
                vectors = self.encoder("dense").run([r["content"] for r in rows])
                for row, vector in zip(rows, vectors, strict=True):
                    row["vector"] = vector
                self.replace([r for r in self.records if r["source"] != name] + rows)
            return {k: rows[0][k] for k in ("document_id","document_version","source")} | {
                "chunks": len(rows), "duplicate": duplicate}

    def delete(self, doc):
        with self.lock:
            remaining = [r for r in self.records if r["document_id"] != doc]
            if len(remaining) == len(self.records):
                raise KeyError(doc)
            self.replace(remaining)

    def documents(self):
        with self.lock:
            grouped = {}
            for row in self.records:
                doc = grouped.setdefault(row["document_id"], {
                    k: row[k] for k in ("document_id","document_version","source")})
                doc["chunks"] = doc.get("chunks", 0) + 1
            return list(grouped.values())

    def search(self, q, mode, pool, k, trace):
        with self.lock:
            return self._search(q, mode, pool, k, trace)

    def _search(self, q, mode, pool, k, trace):
        trace.update(strategy=mode, pool=pool, k=k, dense=[], sparse=[], fusion=[], rerank=[])
        if not self.records:
            return []
        ranks = defaultdict(dict)
        for channel in ("dense", "sparse"):
            if mode not in (channel, "hybrid", "rerank"):
                continue
            started = perf_counter()
            if channel == "dense":
                vec = self.encoder("dense").run(["为这个句子生成表示以用于检索相关文章："+q])[0]
                points = self.vector.query_points("chunks", query=vec, limit=pool).points
                if len(points) != min(pool, len(self.records)):
                    raise RuntimeError("vector index count mismatch")
                hits = []
                for point in points:
                    if point.payload["chunk_id"] != self.records[point.id]["chunk_id"]:
                        raise RuntimeError("vector index identity mismatch")
                    hits.append((point.id, point.score))
            else:
                scores = self.sparse.get_scores(terms(q))
                hits = [(int(i), float(scores[i])) for i in np.argsort(-scores, kind="stable")[:pool]
                        if scores[i] > 0]
            for rank, (i, score) in enumerate(hits, 1):
                ranks[i][channel] = rank
                trace[channel].append(dict(id=self.records[i]["chunk_id"], score=score, rank=rank))
            trace[channel+"_ms"] = (perf_counter()-started)*1000
        start = perf_counter()
        rrf = {i: sum(1/(60+n) for n in channels.values()) for i, channels in ranks.items()}
        ordered = sorted(rrf, key=lambda i: (-rrf[i], i))
        fusion_rank = {i:n for n,i in enumerate(ordered,1)}
        trace["fusion"] = [dict(id=self.records[i]["chunk_id"], score=rrf[i], rank=fusion_rank[i])
                           for i in ordered]
        ordered = ordered[:pool]
        trace["fusion_ms"] = (perf_counter()-start)*1000
        rerank = {}
        if mode == "rerank" and ordered:
            start = perf_counter()
            scores = self.encoder("rerank").run([(q,self.records[i]["content"]) for i in ordered], True)
            rerank = dict(zip(ordered, scores, strict=True))
            ordered.sort(key=rerank.get, reverse=True)
            trace["rerank"] = [dict(id=self.records[i]["chunk_id"], score=rerank[i]) for i in ordered]
            trace["rerank_ms"] = (perf_counter()-start)*1000
        seen, results = set(), []
        for i in ordered:
            row = self.records[i]
            if row["content_hash"] in seen:
                continue
            seen.add(row["content_hash"])
            results.append({key: val for key,val in row.items() if key != "vector"} |
                           dict(ranks=ranks[i], fusion_rank=fusion_rank[i], rerank_score=rerank.get(i)))
            if len(results) == k:
                break
        return results
