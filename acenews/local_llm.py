"""Pinned open editor model that replaces Gemini when ACENEWS_LLM=local.

Every editorial request (source plan, edit, repairs, bilingual audit, static GK
and quiz) already goes through one Gemini-shaped payload. This module answers
that payload from a loopback llama-server on the runner, so no API key, quota,
bill or network call to Google is involved. No network or model load at import.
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

# Pinned, Apache-2.0, not gated. ACENEWS_LLM_MODEL picks one; the CPU runner
# uses the small model, a GPU can take the larger one.
MODELS = {
    "qwen3.5-4b": (
        "unsloth/Qwen3.5-4B-GGUF",
        "e87f176479d0855a907a41277aca2f8ee7a09523",
        "Qwen3.5-4B-Q4_K_M.gguf",
        "00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4",
    ),
    "qwen3.5-9b": (
        "unsloth/Qwen3.5-9B-GGUF",
        "3885219b6810b007914f3a7950a8d1b469d598a5",
        "Qwen3.5-9B-Q4_K_M.gguf",
        "03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8",
    ),
    "gemma-4-12b": (
        "unsloth/gemma-4-12b-it-GGUF",
        "fc034cfff751157913579611efad8462ac1be606",
        "gemma-4-12b-it-Q5_K_M.gguf",
        "32c554c7d1338a23837ae39b3db482213a4a642f96df3b2619f516a2375d16cd",
    ),
}
DEFAULT = "qwen3.5-4b"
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
    """The local model answers alone (local) or as the last tier (chain)."""
    return os.getenv("ACENEWS_LLM", "").strip().lower() in {"local", "chain"}


def choice():
    key = os.getenv("ACENEWS_LLM_MODEL", DEFAULT).strip().lower()
    if key not in MODELS:
        raise ValueError("Unknown ACENEWS_LLM_MODEL " + key)
    return key


def label():
    return "local:" + MODELS[choice()][2].removesuffix(".gguf")


def weights():
    from huggingface_hub import hf_hub_download

    repo, revision, name, _ = MODELS[choice()]
    return hf_hub_download(repo_id=repo, filename=name, revision=revision, token=False)


def verify():
    path = Path(weights())
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != MODELS[choice()][3]:
            raise RuntimeError("editor model integrity failure")
    print("Verified editor model", path.name)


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
    device = os.getenv("ACENEWS_LLM_DEVICE", "")
    placement = (
        ["-ngl", "all", "--device", device, "--fit", "off"]
        if device
        else ["-ngl", "0", "-t", os.getenv("ACENEWS_LLM_THREADS", str(os.cpu_count() or 4))]
    )
    log = tempfile.TemporaryFile()
    started = time.monotonic()
    proc = subprocess.Popen(
        [
            str(binary.resolve()),
            "-m",
            str(Path(weights()).resolve()),
            *placement,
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
                if device and not re.search(
                    rb"offloaded ([1-9]\d*)/\1 layers to GPU", startup
                ):
                    fail("Editor model did not fully offload to CUDA")
                log.close()
                print(
                    "Editor model",
                    label(),
                    "ready on",
                    device or "CPU",
                    "in",
                    round(time.monotonic() - started, 1),
                    "seconds",
                )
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


def request(payload, reserve=True):
    """Same contract as request_gemini_with_fallback: (response, model) or (None, None).

    The chain reserves the article call once itself and passes reserve=False.
    """
    from . import budget

    if reserve:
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
    answer = data["choices"][0]
    finish = {"stop": "STOP", "length": "MAX_TOKENS"}.get(
        answer.get("finish_reason"), "OTHER"
    )
    usage = data.get("usage") or {}
    print(
        "Editor model success:",
        label(),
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
                "content": {"parts": [{"text": answer["message"].get("content") or ""}]},
                "finishReason": finish,
            }
        ]
    }, label()


def write(system, user, max_tokens, grammar):
    """Writer role (ACENEWS_WRITER=editor): grammar-shaped notes or draft text.

    Same contract as models.cpu_generate. The caller already reserved the call.
    """
    from . import budget

    proc, session, endpoint = server()
    if proc.poll() is not None:
        raise RuntimeError("Editor model stopped")
    started = time.monotonic()
    try:
        response = session.post(
            endpoint + "/v1/chat/completions",
            json={
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "max_tokens": max_tokens,
                "temperature": 0,
                "repeat_penalty": 1.05,
                "grammar": grammar,
                "chat_template_kwargs": {"enable_thinking": False},
                "cache_prompt": False,
            },
            timeout=(2, budget.timeout(int(os.getenv("ACENEWS_LLM_TIMEOUT", "900")))),
        )
    except requests.Timeout as exc:
        raise budget.Exhausted("article_timeout") from exc
    response.raise_for_status()
    data = response.json()
    answer = data["choices"][0]
    usage = data.get("usage") or {}
    print(
        "Writer model:",
        label(),
        "| seconds",
        round(time.monotonic() - started, 1),
        "| tokens in",
        usage.get("prompt_tokens"),
        "out",
        usage.get("completion_tokens"),
        "| finish",
        answer.get("finish_reason"),
    )
    if answer.get("finish_reason") != "stop":
        raise ValueError("incomplete_generation")
    return (answer["message"].get("content") or "").strip()
