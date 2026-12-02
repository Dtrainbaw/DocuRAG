import json
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from time import perf_counter
from typing import Annotated, Literal
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints, model_validator
from starlette.concurrency import run_in_threadpool

from . import generation
from .ingestion import validate_name
from .retrieval import Store
from .limits import UploadLimit

LIMIT = 4*1024*1024
log_lock = threading.Lock()


class Question(BaseModel):
    question: Annotated[str,StringConstraints(strip_whitespace=True,min_length=1,max_length=800)]
    strategy: Literal["dense","sparse","hybrid","rerank"] = "hybrid"
    top_k: int = Field(default=5, ge=1, le=20)
    candidates: int = Field(default=16, ge=1, le=50)

    @model_validator(mode="after")
    def check_pool(self):
        if self.top_k > self.candidates:
            raise ValueError("top_k exceeds candidates")
        return self


class Document(BaseModel):
    source: str
    document_id: str
    document_version: str
    chunks: int


class Indexed(Document):
    duplicate: bool


class Citation(BaseModel):
    chunk_id: str
    source: str
    section: str
    title: str
    page_number: int | None
    content: str


class Hit(Citation):
    document_id: str
    document_version: str
    content_hash: str
    ranks: dict[str,int]
    fusion_rank: int
    rerank_score: float | None


class SearchResponse(BaseModel):
    request_id: str
    hits: list[Hit]


class Answer(BaseModel):
    request_id: str
    status: Literal["answered","invalid_citation","evidence_only","insufficient_evidence"]
    answer: str
    citations: list[Citation]


def append_trace(path,trace):
    with log_lock, path.open("a",encoding="utf8") as log:
        log.write(json.dumps(trace,ensure_ascii=False)+"\n")


def create_app(folder=None):
    folder=Path(folder or os.getenv("DOCURAG_STATE","state/live"))

    @asynccontextmanager
    async def lifespan(api):
        api.state.store=await run_in_threadpool(Store,folder,os.getenv("DOCURAG_MODELS","models"))
        yield
        api.state.store.vector.close()

    api=FastAPI(title="DocuRAG",lifespan=lifespan)

    api.add_middleware(UploadLimit,maximum=LIMIT+65536)

    @api.middleware("http")
    async def trace_request(req:Request,call_next):
        if req.url.path not in ("/search","/query"):
            return await call_next(req)
        started=perf_counter()
        t=req.state.trace={"request_id":uuid4().hex,"endpoint":req.url.path}
        try:
            response=await call_next(req)
            t["http_status"]=response.status_code
            response.headers["X-Request-ID"]=t["request_id"]
            return response
        finally:
            t.setdefault("status","error")
            t["duration_ms"]=(perf_counter()-started)*1000
            await run_in_threadpool(append_trace,folder/"trace.jsonl",t)

    @api.get("/health")
    def health():
        return {"status":"ok","documents":len(api.state.store.documents()),
                "loaded_models":list(api.state.store.models)}

    @api.get("/documents",response_model=list[Document])
    def documents():
        return api.state.store.documents()

    @api.post("/documents",response_model=Indexed)
    def upload(file:UploadFile):
        try:
            validate_name(file.filename)
            raw=file.file.read(LIMIT+1)
            if len(raw)>LIMIT:
                raise HTTPException(413,"document exceeds 4 MiB")
            return api.state.store.put(file.filename,raw,os.getenv("DOCURAG_CHUNKING","section"),
                                       int(os.getenv("DOCURAG_SIZE","420")),int(os.getenv("DOCURAG_OVERLAP","50")))
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(503,"index or model unavailable") from exc

    @api.delete("/documents/{document_id}",status_code=204)
    def delete(document_id:str):
        try:
            api.state.store.delete(document_id)
        except KeyError as exc:
            raise HTTPException(404,"unknown document") from exc

    async def retrieve(body,trace):
        try:
            return await run_in_threadpool(api.state.store.search,body.question,body.strategy,
                                           body.candidates,body.top_k,trace)
        except Exception as exc:
            trace["error_type"]=type(exc).__name__
            raise HTTPException(503,"retrieval unavailable") from exc

    @api.post("/search",response_model=SearchResponse)
    async def search(body:Question,req:Request):
        trace=req.state.trace
        hits=await retrieve(body,trace)
        trace.update(status="ok",final=[r["chunk_id"] for r in hits])
        return dict(request_id=trace["request_id"],hits=hits)

    @api.post("/query",response_model=Answer)
    async def query(body:Question,req:Request):
        trace=req.state.trace
        hits=await retrieve(body,trace)
        start=perf_counter()
        try:
            result=await generation.answer(body.question,hits,trace)
        except httpx.TimeoutException as exc:
            raise HTTPException(504,"generation timed out") from exc
        except Exception as exc:
            trace["error_type"]=type(exc).__name__
            raise HTTPException(502,"generation unavailable or malformed response") from exc
        finally:
            trace["generation_ms"]=(perf_counter()-start)*1000
        trace["status"]=result["status"]
        return result | dict(request_id=trace["request_id"])

    return api


app=create_app()


