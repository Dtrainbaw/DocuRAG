"""Score the frozen corpus. Usage: python -m evaluation.run runs/my-run"""
import json
import platform
import sys
from pathlib import Path
from statistics import mean, median
from tempfile import TemporaryDirectory
from time import perf_counter

from app.generation import context
from app.ingestion import digest
from app.retrieval import Store


def save(path,obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2),"utf8")


def matches(ev, row):
    return ev["source"]==row["source"] and ev["quote"] in row["content"]


def score(ev, rows):
    if not ev:
        return None
    return sum(any(matches(e,r) for r in rows) for e in ev)/len(ev)


def run(out):
    manifest=json.loads(Path("data/eval/manifest.json").read_text())
    assert all(digest(Path(p).read_bytes())==expected for p,expected in manifest.items())
    cfg=json.loads(Path("data/eval/config.json").read_text())
    questions=json.loads(Path("data/eval/questions.json").read_text("utf8"))
    expected_models=json.loads(Path("data/model-hashes.json").read_text())
    model_hashes={p:digest(Path(p).read_bytes()) for p in expected_models}
    if model_hashes != expected_models:
        raise ValueError("frozen model checksum mismatch")
    out.mkdir(parents=True,exist_ok=False)
    save(out/"environment.json",dict(python=sys.version,platform=platform.platform(),
         corpus=manifest,config=cfg,models=model_hashes))
    stats=[]
    with TemporaryDirectory() as tmp, (out/"per_question.jsonl").open("w",encoding="utf8") as log:
        s=Store(tmp)
        for strategy,modes in cfg["comparisons"].items():
            for path in sorted(Path("data/documents").glob("*.md")):
                s.put(path.name,path.read_bytes(),strategy,cfg["size"],cfg["overlap"])
            lengths=sorted(len(r["content"]) for r in s.records)
            coverage=mean(any(matches(e,r) for r in s.records) for q in questions for e in q["relevant_evidence"])
            for mode in modes:
                allrows=[]
                # Warm up the corresponding model independently of timed observations.
                s.search("example",mode,cfg["pool"],cfg["k"],{})
                for q in questions:
                    trace={}
                    start=perf_counter()
                    hits=s.search(q["question"],mode,cfg["pool"],cfg["k"],trace)
                    ms=(perf_counter()-start)*1000
                    evidence=q["relevant_evidence"]
                    packed=context(q["question"],hits,cfg["budget"])
                    first=next((i for i,r in enumerate(hits,1) if any(matches(e,r) for e in evidence)),None)
                    row=dict(id=q["question_id"],split=q["split"],strategy=strategy,mode=mode,
                             r5=score(evidence,hits[:5]),r10=score(evidence,hits),
                             packed_recall=score(evidence,packed),rr=(1/first if first else 0) if evidence else None,
                             ms=ms,candidates=len(trace["fusion"]),returned_chars=sum(len(r["content"]) for r in hits),
                             context_chars=sum(len(r["content"]) for r in packed),trace=trace,
                             final=[r["chunk_id"] for r in hits],packed=[r["chunk_id"] for r in packed])
                    allrows.append(row)
                    log.write(json.dumps(row,ensure_ascii=False)+"\n")
                    log.flush()
                for split in ("dev","holdout"):
                    rows=[r for r in allrows if r["split"]==split]
                    metrics={k:mean(r[k] for r in rows if r[k] is not None) for k in (
                        "r5","r10","rr","packed_recall","ms","candidates","context_chars","returned_chars")}
                    stats.append(dict(strategy=strategy,mode=mode,split=split,n=len(rows),
                                      answerable=sum(r["rr"] is not None for r in rows),chunks=len(lengths),
                                      length_min=lengths[0],length_median=median(lengths),length_max=lengths[-1],
                                      coverage=coverage,**metrics))
                save(out/"summary.json",stats)
            save(out/(strategy+"-chunks.json"),[{k:v for k,v in r.items() if k!="vector"} for r in s.records])

if __name__=="__main__":
    run(Path(sys.argv[1]))


