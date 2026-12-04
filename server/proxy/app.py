import asyncio
import hmac
import json
import os
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

API_KEY = os.environ["HANDSON_API_KEY"]
OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://ollama:11434").rstrip("/")
FIXED_MODEL = os.environ.get("FIXED_MODEL", "gemma4:e4b")
NUM_CTX = int(os.environ.get("NUM_CTX", "4096"))
MAX_CONCURRENT = int(os.environ.get("MAX_CONCURRENT", "10"))
MAX_WAITING = int(os.environ.get("MAX_WAITING", "40"))
MAX_TOKENS_CAP = int(os.environ.get("MAX_TOKENS_CAP", "1024"))
DEFAULT_MAX_TOKENS = int(os.environ.get("DEFAULT_MAX_TOKENS", "512"))
MAX_BODY_BYTES = int(os.environ.get("MAX_BODY_BYTES", "32768"))
MAX_MESSAGES = int(os.environ.get("MAX_MESSAGES", "30"))
MAX_CONTENT_CHARS = int(os.environ.get("MAX_CONTENT_CHARS", "6000"))
PER_IP_RPM = int(os.environ.get("PER_IP_RPM", "60"))
GLOBAL_RPM = int(os.environ.get("GLOBAL_RPM", "240"))
QUEUE_TIMEOUT_SEC = float(os.environ.get("QUEUE_TIMEOUT_SEC", "45"))
REQUEST_TIMEOUT_SEC = float(os.environ.get("REQUEST_TIMEOUT_SEC", "90"))

ALLOWED_ROLES = {"system", "user", "assistant"}

semaphore = asyncio.Semaphore(MAX_CONCURRENT)
waiting_count = 0
ip_hits: dict[str, deque[float]] = {}
global_hits: deque[float] = deque()
http_client: httpx.AsyncClient | None = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    global http_client
    timeout = httpx.Timeout(connect=10.0, read=REQUEST_TIMEOUT_SEC, write=15.0, pool=10.0)
    http_client = httpx.AsyncClient(base_url=OLLAMA_BASE_URL, timeout=timeout)
    try:
        yield
    finally:
        await http_client.aclose()


app = FastAPI(
    title="GDGoC Hands-on Guard Proxy",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


def extract_client_ip(request: Request) -> str:
    cf_ip = request.headers.get("cf-connecting-ip")
    if cf_ip:
        return cf_ip.strip()
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def verify_auth(request: Request) -> None:
    auth = request.headers.get("authorization", "")
    prefix = "Bearer "
    if not auth.startswith(prefix):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header")
    token = auth[len(prefix):].strip()
    if not token or not hmac.compare_digest(token, API_KEY):
        raise HTTPException(status_code=401, detail="Invalid API key")


def check_rate_limit(client_ip: str) -> None:
    now = time.monotonic()
    cutoff = now - 60.0

    while global_hits and global_hits[0] < cutoff:
        global_hits.popleft()
    if len(global_hits) >= GLOBAL_RPM:
        raise HTTPException(status_code=429, detail="Global rate limit exceeded, please retry shortly")

    bucket = ip_hits.setdefault(client_ip, deque())
    while bucket and bucket[0] < cutoff:
        bucket.popleft()
    if len(bucket) >= PER_IP_RPM:
        raise HTTPException(status_code=429, detail="Per-client rate limit exceeded, please slow down")

    global_hits.append(now)
    bucket.append(now)

    if len(ip_hits) > 500:
        stale = [ip for ip, q in ip_hits.items() if not q or q[-1] < cutoff]
        for ip in stale:
            del ip_hits[ip]


def sanitize_messages(raw_messages: Any) -> list[dict[str, str]]:
    if not isinstance(raw_messages, list) or not raw_messages:
        raise HTTPException(status_code=400, detail="'messages' must be a non-empty list")
    if len(raw_messages) > MAX_MESSAGES:
        raw_messages = raw_messages[-MAX_MESSAGES:]

    cleaned: list[dict[str, str]] = []
    for msg in raw_messages:
        if not isinstance(msg, dict):
            raise HTTPException(status_code=400, detail="Each message must be an object")
        role = msg.get("role")
        content = msg.get("content")
        if role not in ALLOWED_ROLES:
            raise HTTPException(status_code=400, detail=f"Unsupported role: {role}")
        if not isinstance(content, str):
            raise HTTPException(status_code=400, detail="Message 'content' must be a string")
        if len(content) > MAX_CONTENT_CHARS:
            raise HTTPException(status_code=400, detail=f"Message content exceeds {MAX_CONTENT_CHARS} chars")
        cleaned.append({"role": role, "content": content})
    return cleaned


def clamp_float(value: Any, default: float, low: float, high: float, name: str) -> float:
    if value is None:
        return default
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise HTTPException(status_code=400, detail=f"'{name}' must be a number")
    return max(low, min(high, float(value)))


def parse_max_tokens(body: dict[str, Any]) -> int:
    raw = body.get("max_completion_tokens", body.get("max_tokens"))
    if raw is None:
        return DEFAULT_MAX_TOKENS
    if not isinstance(raw, int) or isinstance(raw, bool) or raw < 1:
        raise HTTPException(status_code=400, detail="'max_tokens' must be a positive integer")
    return min(raw, MAX_TOKENS_CAP)


def build_ollama_payload(body: dict[str, Any], stream: bool) -> dict[str, Any]:
    messages = sanitize_messages(body.get("messages"))
    temperature = clamp_float(body.get("temperature"), 0.7, 0.0, 2.0, "temperature")
    top_p = clamp_float(body.get("top_p"), 1.0, 0.01, 1.0, "top_p")
    max_tokens = parse_max_tokens(body)

    options: dict[str, Any] = {
        "temperature": temperature,
        "top_p": top_p,
        "top_k": 0,
        "num_ctx": NUM_CTX,
        "num_predict": max_tokens,
    }
    stop = body.get("stop")
    if isinstance(stop, str) and stop:
        options["stop"] = [stop]
    elif isinstance(stop, list) and all(isinstance(s, str) for s in stop[:4]):
        options["stop"] = stop[:4]

    return {
        "model": FIXED_MODEL,
        "messages": messages,
        "stream": stream,
        "think": False,
        "options": options,
    }


def make_finish_reason(ollama_data: dict[str, Any]) -> str:
    return "length" if ollama_data.get("done_reason") == "length" else "stop"


def to_openai_response(ollama_data: dict[str, Any], req_id: str, created: int) -> dict[str, Any]:
    msg = ollama_data.get("message") or {}
    prompt_tokens = int(ollama_data.get("prompt_eval_count") or 0)
    completion_tokens = int(ollama_data.get("eval_count") or 0)
    return {
        "id": req_id,
        "object": "chat.completion",
        "created": created,
        "model": FIXED_MODEL,
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": msg.get("content", ""),
                },
                "finish_reason": make_finish_reason(ollama_data),
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def format_sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/v1/models")
async def list_models(request: Request) -> dict[str, Any]:
    verify_auth(request)
    return {
        "object": "list",
        "data": [
            {
                "id": FIXED_MODEL,
                "object": "model",
                "created": 1733280000,
                "owned_by": "gdgoc-handson",
            }
        ],
    }


@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    global waiting_count
    verify_auth(request)
    check_rate_limit(extract_client_ip(request))

    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Request payload too large")

    raw_bytes = await request.body()
    if len(raw_bytes) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Request payload too large")

    try:
        body = json.loads(raw_bytes)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON") from exc

    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="JSON body must be an object")

    stream = bool(body.get("stream", False))
    stream_options = body.get("stream_options") or {}
    include_usage = isinstance(stream_options, dict) and bool(stream_options.get("include_usage", False))
    ollama_payload = build_ollama_payload(body, stream=stream)

    if waiting_count >= MAX_WAITING:
        raise HTTPException(status_code=429, detail="Server busy, please retry in a moment")

    waiting_count += 1
    acquired = False
    try:
        await asyncio.wait_for(semaphore.acquire(), timeout=QUEUE_TIMEOUT_SEC)
        acquired = True
    except asyncio.TimeoutError as exc:
        raise HTTPException(status_code=503, detail="Request queued too long, please retry") from exc
    finally:
        waiting_count -= 1

    req_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
    created = int(time.time())
    assert http_client is not None

    if not stream:
        try:
            resp = await http_client.post("/api/chat", json=ollama_payload)
            if resp.status_code != 200:
                raise HTTPException(status_code=502, detail="Upstream LLM error")
            return JSONResponse(to_openai_response(resp.json(), req_id, created))
        finally:
            if acquired:
                semaphore.release()

    async def event_stream():
        try:
            yield format_sse({
                "id": req_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": FIXED_MODEL,
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}],
            })
            async with http_client.stream("POST", "/api/chat", json=ollama_payload) as resp:
                if resp.status_code != 200:
                    yield format_sse({"error": {"message": "Upstream LLM error", "type": "server_error"}})
                    yield "data: [DONE]\n\n"
                    return
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    chunk = json.loads(line)
                    content = (chunk.get("message") or {}).get("content", "")
                    if content:
                        yield format_sse({
                            "id": req_id,
                            "object": "chat.completion.chunk",
                            "created": created,
                            "model": FIXED_MODEL,
                            "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": None}],
                        })
                    if chunk.get("done"):
                        final_chunk: dict[str, Any] = {
                            "id": req_id,
                            "object": "chat.completion.chunk",
                            "created": created,
                            "model": FIXED_MODEL,
                            "choices": [{"index": 0, "delta": {}, "finish_reason": make_finish_reason(chunk)}],
                        }
                        if include_usage:
                            pt = int(chunk.get("prompt_eval_count") or 0)
                            ct = int(chunk.get("eval_count") or 0)
                            final_chunk["usage"] = {
                                "prompt_tokens": pt,
                                "completion_tokens": ct,
                                "total_tokens": pt + ct,
                            }
                        yield format_sse(final_chunk)
                        break
            yield "data: [DONE]\n\n"
        finally:
            semaphore.release()

    try:
        return StreamingResponse(event_stream(), media_type="text/event-stream")
    except Exception:
        semaphore.release()
        raise
