"""Pinned open editor model that replaces Gemini when ACENEWS_LLM=local.

Every editorial request (source plan, edit, repairs, bilingual audit, static GK
and quiz) already goes through one Gemini-shaped payload. This module answers
that payload from a loopback llama-server on the Kaggle GPU, so no API key, quota
or network call to Google is involved. No network or model load at import.
"""

import atexit
import hashlib
import os
import re
import subprocess
import tempfile
import time
from functools import lru_cache
from pathlib import Path

import requests

REPO = "unsloth/gemma-4-12b-it-GGUF"
REVISION = "fc034cfff751157913579611efad8462ac1be606"
NAME = "gemma-4-12b-it-Q5_K_M.gguf"
SHA256 = "32c554c7d1338a23837ae39b3db482213a4a642f96df3b2619f516a2375d16cd"
LABEL = "local:gemma-4-12b-it-Q5_K_M"
PORT = 18872
CONTEXT = 16384
# Long Hindi translations and eight-question quizzes fit well inside this.
MAX_OUTPUT = 4096
TYPES = {
    "OBJECT": "object",
    "ARRAY": "array",
    "STRING": "string",
    "BOOLEAN": "boolean",
    "INTEGER": "integer",
    "NUMBER": "number",
}
# Gemini-only annotations with no effect on llama.cpp's JSON grammar.
DROPPED = {"nullable", "propertyOrdering", "format", "description", "title"}


def enabled():
    return os.getenv("ACENEWS_LLM", "").strip().lower() == "local"


def weights():
    from huggingface_hub import hf_hub_download

    # Apache-2.0 and not gated: no token is needed or sent.
    return hf_hub_download(
        repo_id=REPO, filename=NAME, revision=REVISION, token=False
    )


def verify():
    path = Path(weights())
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != SHA256:
            raise RuntimeError("editor model integrity failure")
    print("Verified editor model", NAME)


def json_schema(schema):
    """Translate a Gemini responseSchema into standard JSON Schema."""
    if isinstance(schema, list):
        return [json_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    out = {}
    for key, value in schema.items():
        if key in DROPPED:
            continue
        if key == "type" and isinstance(value, str):
            out[key] = TYPES.get(value.upper(), value.lower())
        elif key == "properties":
            out[key] = {name: json_schema(item) for name, item in value.items()}
        elif key in {"items", "anyOf"}:
            out[key] = json_schema(value)
        else:
            out[key] = value
    if schema.get("nullable") and isinstance(out.get("type"), str):
        out["type"] = [out["type"], "null"]
    return out


def _environment():
    # Never hand API credentials to the model process.
    env = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]}
    for name in ("LD_LIBRARY_PATH", "CUDA_VISIBLE_DEVICES"):
        if name in os.environ:
            env[name] = os.environ[name]
    libraries = os.getenv("ACENEWS_LLAMA_LIB")
    if libraries:
        env["LD_LIBRARY_PATH"] = os.pathsep.join(
            filter(None, (libraries, env.get("LD_LIBRARY_PATH")))
        )
    return env


@lru_cache(maxsize=1)
def server():
    binary = Path(os.environ.get("ACENEWS_LLAMA_BIN", ".models/llama")) / "llama-server"
    endpoint = f"http://127.0.0.1:{PORT}"
    device = os.getenv("ACENEWS_LLM_DEVICE", "CUDA0")
    log = tempfile.TemporaryFile()
    proc = subprocess.Popen(
        [
            str(binary.resolve()),
            "-m",
            str(Path(weights()).resolve()),
            "-ngl",
            "all",
            "--device",
            device,
            "--fit",
            "off",
            "-c",
            str(CONTEXT),
            "-np",
            "1",
            "--jinja",
            "--reasoning",
            "off",
            "--host",
            "127.0.0.1",
            "--port",
            str(PORT),
            "--no-webui",
        ],
        env=_environment(),
        cwd=binary.resolve().parent,
        stdout=subprocess.DEVNULL,
        stderr=log,
    )
    atexit.register(proc.terminate)
    session = requests.Session()
    session.trust_env = False

    def startup_log():
        # Startup output only: no prompt has been sent yet.
        return os.pread(log.fileno(), 1024 * 1024, 0)

    def fail(message):
        proc.terminate()
        tail = startup_log()[-3000:].decode("utf-8", "replace")
        print("Editor server log tail:\n" + tail)
        raise RuntimeError(message)

    for _ in range(1200):
        if proc.poll() is not None:
            fail("llama-server exited before loading the editor model")
        try:
            if session.get(endpoint + "/health", timeout=1).ok:
                startup = startup_log()
                if not re.search(rb"offloaded ([1-9]\d*)/\1 layers to GPU", startup):
                    fail("Editor model did not fully offload to CUDA")
                log.close()
                print("Editor model", NAME, "fully offloaded to", device)
                return proc, session, endpoint
        except requests.ConnectionError:
            pass
        time.sleep(0.5)
    fail("Editor model startup timed out")


def _text(payload):
    return "".join(
        part.get("text", "")
        for content in payload.get("contents", [])
        for part in content.get("parts", [])
    )


def body(payload):
    config = payload.get("generationConfig", {})
    request = {
        "messages": [{"role": "user", "content": _text(payload)}],
        "temperature": float(config.get("temperature", 0.1)),
        "max_tokens": min(int(config.get("maxOutputTokens", MAX_OUTPUT)), MAX_OUTPUT),
        "chat_template_kwargs": {"enable_thinking": False},
        "cache_prompt": False,
    }
    schema = config.get("responseSchema")
    if schema:
        request["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "response", "schema": json_schema(schema)},
        }
    elif config.get("responseMimeType") == "application/json":
        request["response_format"] = {"type": "json_object"}
    return request


def request(payload):
    """Same contract as request_gemini_with_fallback: (response, model) or (None, None)."""
    from . import budget

    budget.reserve()
    proc, session, endpoint = server()
    if proc.poll() is not None:
        print("Editor model stopped")
        return None, None
    started = time.monotonic()
    try:
        response = session.post(
            endpoint + "/v1/chat/completions",
            json=body(payload),
            timeout=(2, budget.timeout(int(os.getenv("ACENEWS_LLM_TIMEOUT", "900")))),
        )
    except requests.Timeout as exc:
        raise budget.Exhausted("article_timeout") from exc
    except requests.RequestException as exc:
        print("Editor model request failed:", type(exc).__name__)
        return None, None
    if not response.ok:
        print("Editor model HTTP", response.status_code)
        return None, None
    data = response.json()
    choice = data["choices"][0]
    finish = {"stop": "STOP", "length": "MAX_TOKENS"}.get(
        choice.get("finish_reason"), "OTHER"
    )
    usage = data.get("usage") or {}
    print(
        "Editor model success:",
        LABEL,
        "| seconds",
        round(time.monotonic() - started, 1),
        "| tokens in",
        usage.get("prompt_tokens"),
        "out",
        usage.get("completion_tokens"),
        "| finish",
        finish,
    )
    return {
        "candidates": [
            {
                "content": {"parts": [{"text": choice["message"].get("content") or ""}]},
                "finishReason": finish,
            }
        ]
    }, LABEL
