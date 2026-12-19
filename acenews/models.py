"""Pinned AceBrain news model and the existing Hindi engine. No network at import."""

import hashlib
import os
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


def prepare():
    for directory, expected in (
        (
            qwen_snapshot(),
            "dd924a11b4c220f385b51ffa522daea7c9f3d850e31b162bb5661df483c6d3ee",
        ),
        (
            indic.model_snapshot(),
            "0039e4304e9889acc5c8350a193311d07aa5399b6d9fb0445e8fde19e3533bb5",
        ),
    ):
        with (Path(directory) / "model.safetensors").open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                raise RuntimeError("model integrity failure")
        print("Verified model revision", Path(directory).name)


@lru_cache(maxsize=1)
def writer():
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    torch.set_num_threads(int(os.getenv("ACENEWS_CPU_THREADS", "4")))
    path = qwen_snapshot()
    tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True)
    # Quantize one block at a time to bound peak RSS on a hosted x64 CPU runner.
    quantized = "fbgemm" in torch.backends.quantized.supported_engines
    model = AutoModelForCausalLM.from_pretrained(
        path,
        torch_dtype=torch.bfloat16 if quantized else torch.float32,
        low_cpu_mem_usage=True,
        use_safetensors=True,
        local_files_only=True,
    ).eval()
    if quantized:
        for block in model.model.layers:
            torch.ao.quantization.quantize_dynamic(
                block.float(), {torch.nn.Linear}, dtype=torch.qint8, inplace=True
            )
        model.float()
        torch.ao.quantization.quantize_dynamic(
            model,
            {"lm_head": torch.ao.quantization.default_dynamic_qconfig},
            inplace=True,
        )
    return tokenizer, model


def generate(prompt, data, max_tokens):
    import torch
    import json

    tokenizer, model = writer()
    # JSON quoting alone would not escape Qwen's special chat delimiters.
    payload = json.dumps(data, ensure_ascii=False).replace("<", r"\u003c")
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
