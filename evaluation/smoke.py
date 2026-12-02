"""Use an empty, dedicated server for the HTTP lifecycle test."""
import argparse
import json
import time
from pathlib import Path

import httpx


def run(base,out):
    with httpx.Client(base_url=base,timeout=60,trust_env=False) as client:
        for _ in range(80):
            try:
                if client.get("/health").is_success:
                    break
            except httpx.TransportError:
                pass
            time.sleep(.25)
        def call(method,path,**kwargs):
            r=client.request(method,path,**kwargs)
            r.raise_for_status()
            return r.json() if r.content else None

        assert call("GET","/health")["documents"]==0,"use an empty smoke instance"
        assert client.get("/docs").is_success
        path=Path("data/documents/statistics.md")
        doc=call("POST","/documents",files={"file":(path.name,path.read_bytes())})
        q={"question":"median_low 在偶数个数据点时选哪个数？","strategy":"rerank","top_k":2}
        results=dict(indexed=doc,documents=call("GET","/documents"),
                     search=call("POST","/search",json=q),query=call("POST","/query",json=q))
        assert results["query"]["status"]=="evidence_only"
        assert results["search"]["hits"][0]["section"]=="median_low"
        call("DELETE","/documents/"+doc["document_id"])
        results["after_delete"]=call("GET","/documents")
        assert results["after_delete"]==[]
        Path(out).write_text(json.dumps(results,ensure_ascii=False,indent=2),"utf8")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("base")
    parser.add_argument("out")
    args=parser.parse_args()
    run(args.base,args.out)


