"""Qwen calls for the relevance job, on the news pipeline's own runtime (acenews.models).

Linux (GitHub Actions), or RELEVANCE_LLAMA_SERVER=1: the pinned GGUF through the loopback
llama-server, with the JSON shape enforced by a schema. Otherwise the same Qwen revision
through transformers, and the JSON is parsed. Temperature 0, one retry on invalid
JSON, then QwenError. Prompts and answers are never printed.
"""

import gc
import json
import os
import re

MAX_INPUT_TOKENS = 3200      # llama-server runs Qwen with a 4096-token context
RETRY_HINT = "\nReturn valid JSON only, exactly in the requested shape."


class QwenError(RuntimeError):
    pass


def safe(text):
    """Untrusted text must not contain Qwen's chat delimiters."""
    return (text or "").replace("<|", "< |").replace("|>", "| >")


def chat(system, user):
    return (f"<|im_start|>system\n{system}<|im_end|>\n"
            f"<|im_start|>user\n{user}<|im_end|>\n<|im_start|>assistant\n")


def server_generate(system, user, schema, max_tokens):
    from acenews import models

    proc, session, endpoint = models.cpu_writer()
    if proc.poll() is not None:
        raise QwenError("qwen_stopped")
    response = session.post(endpoint + "/completion", json={
        "prompt": chat(system, user), "n_predict": max_tokens, "temperature": 0,
        "json_schema": schema, "stop": ["<|im_end|>"], "cache_prompt": False,
    }, timeout=(2, 900))
    response.raise_for_status()
    out = response.json()
    if out.get("tokens_evaluated", 0) > MAX_INPUT_TOKENS:
        raise QwenError("oversize")
    if out.get("truncated") or out.get("stop_type") == "limit":
        raise ValueError("incomplete_generation")
    return out["content"]


def local_generate(system, user, max_tokens):
    import torch
    from acenews import models

    tokenizer, model = models.writer()
    inputs = tokenizer.apply_chat_template(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        add_generation_prompt=True, return_tensors="pt", return_dict=True)
    if inputs.input_ids.shape[1] > MAX_INPUT_TOKENS:
        raise QwenError("oversize")
    with torch.inference_mode():
        ids = model.generate(**inputs, max_new_tokens=max_tokens, do_sample=False,
                             temperature=None, top_p=None, top_k=None)
    generated = ids[0, inputs.input_ids.shape[1]:]
    if int(generated[-1]) != tokenizer.eos_token_id:
        raise ValueError("incomplete_generation")
    return tokenizer.decode(generated, skip_special_tokens=True)


def use_server():
    """The pipeline's llama-server: always on Linux; on a developer machine when
    RELEVANCE_LLAMA_SERVER=1 and ACENEWS_LLAMA_BIN names a llama.cpp build."""
    from acenews import models

    return models.USE_GGUF or os.getenv("RELEVANCE_LLAMA_SERVER") == "1"


def generate(system, user, schema, max_tokens):
    user = safe(user)
    if use_server():
        return server_generate(system, user, schema, max_tokens)
    return local_generate(system, user, max_tokens)


def release():
    """Free the in-process model between stages (no-op for llama-server)."""
    from acenews import models

    models.writer.cache_clear()
    gc.collect()


def parse(text):
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    return json.loads(text)


def ask_json(system, user, schema, max_tokens, check, gen=None):
    """check(value) raises ValueError/KeyError/TypeError on a wrong shape."""
    gen = gen or generate
    for hint in ("", RETRY_HINT):
        try:
            value = parse(gen(system, user + hint, schema, max_tokens))
            check(value)
            return value
        except (ValueError, KeyError, TypeError):
            continue
    raise QwenError("invalid_json")
