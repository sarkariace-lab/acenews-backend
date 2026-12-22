"""Pinned AceBrain news model and the existing Hindi engine. No network at import."""

import hashlib
import os
import sys
import atexit
import subprocess
import time
import requests
import json
import re
import tempfile
from functools import lru_cache
from pathlib import Path

from . import indic

MODEL = "Qwen/Qwen2.5-1.5B-Instruct"
REVISION = "989aa7980e4cf806f80c7fef2b1adb7bc71aa306"
FILES = [
    "config.json",
    "generation_config.json",
    "merges.txt",
    "model.safetensors",
    "tokenizer.json",
    "tokenizer_config.json",
    "vocab.json",
]


def qwen_snapshot():
    from huggingface_hub import snapshot_download

    args = dict(repo_id=MODEL, revision=REVISION, allow_patterns=FILES, token=False)
    try:
        path = snapshot_download(**args, local_files_only=True)
        if not all((Path(path) / name).is_file() for name in FILES):
            raise FileNotFoundError
        return path
    except OSError:
        return snapshot_download(**args, max_workers=2)


GGUF = "Qwen/Qwen2.5-1.5B-Instruct-GGUF"
GGUF_REV = "91cad51170dc346986eccefdc2dd33a9da36ead9"
GGUF_NAME = "qwen2.5-1.5b-instruct-q8_0.gguf"
USE_GGUF = sys.platform == "linux"


def cpu_path():
    from huggingface_hub import hf_hub_download

    return hf_hub_download(
        repo_id=GGUF, filename=GGUF_NAME, revision=GGUF_REV, token=False
    )


def prepare():
    writer_file = (
        (
            Path(cpu_path()),
            "d7efb072e7724d25048a4fda0a3e10b04bdef5d06b1403a1c93bd9f1240a63c8",
        )
        if USE_GGUF
        else (
            Path(qwen_snapshot()) / "model.safetensors",
            "dd924a11b4c220f385b51ffa522daea7c9f3d850e31b162bb5661df483c6d3ee",
        )
    )
    for path, expected in (
        writer_file,
        (
            Path(indic.model_snapshot()) / "model.safetensors",
            "0039e4304e9889acc5c8350a193311d07aa5399b6d9fb0445e8fde19e3533bb5",
        ),
    ):
        with path.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                raise RuntimeError("model integrity failure")
        print("Verified model revision", path.parent.name)
    from . import local_llm

    if local_llm.enabled():
        local_llm.verify()


@lru_cache(maxsize=1)
def cpu_writer():
    # One loopback-only model process per job. Do not pass API credentials.
    binary = Path(os.environ.get("ACENEWS_LLAMA_BIN", ".models/llama")) / "llama-server"
    endpoint = "http://127.0.0.1:18871"
    cuda = os.getenv("ACENEWS_CUDA") == "1"
    env = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]}
    if cuda:
        for name in ("LD_LIBRARY_PATH", "CUDA_VISIBLE_DEVICES"):
            if name in os.environ:
                env[name] = os.environ[name]
        libraries = os.getenv("ACENEWS_LLAMA_LIB")
        if libraries:
            env["LD_LIBRARY_PATH"] = os.pathsep.join(
                filter(None, (libraries, env.get("LD_LIBRARY_PATH")))
            )
    # b13494 can start even when GPU offload is unavailable. Check the actual
    # layer count before accepting requests. Never send prompts to the job log.
    log = tempfile.TemporaryFile() if cuda else None
    proc = subprocess.Popen(
        [
            str(binary.resolve()),
            "-m",
            str(Path(cpu_path()).resolve()),
            "-ngl",
            "all" if cuda else "0",
            *(["--device", "CUDA0", "--fit", "off"] if cuda else ["--log-disable"]),
            "-c",
            "4096",
            "-t",
            os.getenv("ACENEWS_CPU_THREADS", "2"),
            "-np",
            "1",
            "--host",
            "127.0.0.1",
            "--port",
            "18871",
            "--no-webui",
        ],
        env=env,
        cwd=binary.resolve().parent,
        stdout=subprocess.DEVNULL,
        stderr=log if cuda else subprocess.DEVNULL,
    )
    atexit.register(proc.terminate)
    session = requests.Session()
    session.trust_env = False
    for _ in range(120):
        if proc.poll() is not None:
            raise RuntimeError("llama-server exited before loading Qwen")
        try:
            if session.get(endpoint + "/health", timeout=1).ok:
                if cuda:
                    startup = os.pread(log.fileno(), 1024 * 1024, 0)
                    log.close()
                    if not re.search(rb"offloaded ([1-9]\d*)/\1 layers to GPU", startup):
                        proc.terminate()
                        raise RuntimeError("Qwen did not fully offload to CUDA")
                    print("Qwen Q8_0 fully offloaded to CUDA0")
                return proc, session, endpoint
        except requests.ConnectionError:
            pass
        time.sleep(0.5)
    proc.terminate()
    raise RuntimeError("Qwen startup timed out")


def cpu_generate(prompt, payload, max_tokens, notes):
    from . import budget

    # Constrain only structure. Qwen supplies every word, including both headlines.
    pattern = (
        r"""root ::= "- " text "\n- " text "\n- " text ("\n- " text){0,5}"""
        if notes
        else r"""root ::= "Title: " text "\nCard: " text "\nSummary: " text "\nBody: " text "\nMechanism: " text "\nImpact: " text "\nEvent: " text "\nBackground: " text "\nSignificance: " text "\nExam: " text ("\nFact: " text){3} ("\nRevise: " text){3}"""
    )
    grammar = pattern + "\n" + r"""text ::= [^\r\n]+"""
    message = (
        f"<|im_start|>system\n{prompt}<|im_end|>\n"
        f"<|im_start|>user\n{payload}<|im_end|>\n<|im_start|>assistant\n"
    )
    proc, session, endpoint = cpu_writer()
    if proc.poll() is not None:
        raise RuntimeError("Qwen stopped")
    try:
        response = session.post(
            endpoint + "/completion",
            json={
                "prompt": message,
                "n_predict": max_tokens,
                "temperature": 0,
                "repeat_penalty": 1.05,
                "grammar": grammar,
                "stop": ["<|im_end|>"],
                "cache_prompt": False,
            },
            timeout=(2, budget.timeout(180)),
        )
    except requests.Timeout as exc:
        # The read timeout is the article's remaining budget. Reporting it as a
        # network failure discarded the draft and hid the real cause.
        raise budget.Exhausted("article_timeout") from exc
    response.raise_for_status()
    result = response.json()
    if (
        result.get("truncated")
        or result.get("stop_type") == "limit"
        or result["tokens_predicted"] >= max_tokens
    ):
        raise ValueError("incomplete_generation")
    return result["content"].strip()


@lru_cache(maxsize=1)
def writer():
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    torch.set_num_threads(int(os.getenv("ACENEWS_CPU_THREADS", "4")))
    path = qwen_snapshot()
    tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True)
    model = AutoModelForCausalLM.from_pretrained(
        path,
        torch_dtype=torch.float32,
        low_cpu_mem_usage=True,
        use_safetensors=True,
        local_files_only=True,
    ).eval()
    return tokenizer, model


def generate(prompt, data, max_tokens):
    # JSON quoting alone would not escape Qwen's special chat delimiters.
    payload = json.dumps(data, ensure_ascii=False).replace("<", r"\u003c")
    if USE_GGUF:
        return cpu_generate(prompt, payload, max_tokens, isinstance(data, str))
    import torch

    tokenizer, model = writer()
    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": payload},
    ]
    inputs = tokenizer.apply_chat_template(
        messages, add_generation_prompt=True, return_tensors="pt", return_dict=True
    )
    if inputs.input_ids.shape[1] > 2304:
        raise ValueError("oversize")
    with torch.inference_mode():
        ids = model.generate(
            **inputs,
            max_new_tokens=max_tokens,
            do_sample=False,
            temperature=None,
            top_p=None,
            top_k=None,
            repetition_penalty=1.05,
        )
    generated = ids[0, inputs.input_ids.shape[1] :]
    if int(generated[-1]) != tokenizer.eos_token_id:
        raise ValueError("incomplete_generation")
    return tokenizer.decode(generated, skip_special_tokens=True).strip()


if __name__ == "__main__":
    prepare()
