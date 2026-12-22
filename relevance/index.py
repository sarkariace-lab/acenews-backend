"""Index pieces shared by build_index (private exam-data workflow) and the relevance job.

Standard library at import time; numpy, torch and transformers load only when
vectors are built or compared.
"""

import hashlib
import math
import re
from collections import Counter
from datetime import date

from .loader import norm, year_int

# Dense embeddings: BGE-M3, CLS pooling, L2-normalised, stored as float16.
MODEL = "BAAI/bge-m3"
REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
MODEL_FILES = ["config.json", "pytorch_model.bin", "sentencepiece.bpe.model",
               "special_tokens_map.json", "tokenizer.json", "tokenizer_config.json"]
WEIGHTS_SHA256 = "b5e0ce3470abf5ef3831aa1bd5553b486803e83251590ab7ff35a117cf6aad38"
DIM = 1024
MAX_TOKENS = 512
EXPLANATION_WORDS = 300
NEAR_DUPLICATE = 0.95

BM25_K1, BM25_B = 1.5, 0.75
TOPIC_YEARS = 10

# What clusters.jsonl keeps: enough to show a match in the app, nothing else.
RECORD_FIELDS = ("cluster_id", "question_id", "member_ids", "is_pyq", "occurrences",
                 "subject", "topic", "subtopic", "year", "question_en", "question_hi",
                 *(f"option_{x}_{lang}" for lang in ("en", "hi") for x in "abcd"),
                 "answer_letter", "answer_en", "explanation_en", "explanation_hi")
TOKEN = re.compile(r"\w+")


def record(c):
    out = {k: c.get(k, "") for k in RECORD_FIELDS}
    out["tags"] = [list(t) for t in c["tags"]]
    return out


def embed_text(c):
    """question + correct answer + topic + subtopic + the start of the explanation."""
    explanation = " ".join((c.get("explanation_en") or "").split()[:EXPLANATION_WORDS])
    parts = [c["question_en"], "Answer: " + c["answer_en"], c.get("topic", ""),
             c.get("subtopic", ""), explanation]
    return "\n".join(p.strip() for p in parts if p and p.strip())


def bm25_text(c):
    return " ".join([c["question_en"], c["answer_en"], c.get("explanation_en", "")])


def text_hash(text):
    """Changes when the text or the embedding model changes: then the vector is rebuilt."""
    return hashlib.sha256(f"{MODEL}@{REVISION}\n{text}".encode()).hexdigest()[:16]


def plan_embeddings(cluster_ids, hashes, previous=None):
    """Row of the previous vectors to reuse for each cluster, or None to embed it again.

    previous: the old meta.json ({'cluster_ids': [...], 'hashes': [...]}) or None."""
    old = {}
    if previous:
        old = {(cid, h): row for row, (cid, h) in
               enumerate(zip(previous["cluster_ids"], previous["hashes"], strict=True))}
    return [old.get(key) for key in zip(cluster_ids, hashes, strict=True)]


# ---------------------------------------------------------------- BM25

def tokenize(text):
    """Lower-case words, no stemming, so names stay exact. Single characters are dropped."""
    return [t for t in TOKEN.findall(norm(text)) if len(t) > 1]


def bm25_build(texts, k1=BM25_K1, b=BM25_B):
    """A JSON-safe BM25 index (no pickle)."""
    docs = [Counter(tokenize(t)) for t in texts]
    lengths = [sum(d.values()) for d in docs]
    df = Counter(term for d in docs for term in d)
    return {"k1": k1, "b": b, "n": len(docs),
            "avgdl": sum(lengths) / len(docs) if docs else 0.0,
            "lengths": lengths, "df": dict(sorted(df.items())),
            "tf": [dict(sorted(d.items())) for d in docs]}


def bm25_scores(index, query):
    n, k1, b, avgdl = index["n"], index["k1"], index["b"], index["avgdl"] or 1.0
    df = index["df"]
    idf = {t: math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5)) for t in set(tokenize(query)) if t in df}
    scores = []
    for tf, dl in zip(index["tf"], index["lengths"], strict=True):
        s = 0.0
        for t, w in idf.items():
            f = tf.get(t)
            if f:
                s += w * f * (k1 + 1) / (f + k1 * (1 - b + b * dl / avgdl))
        scores.append(s)
    return scores


def bm25_top(index, query, k):
    """Positions of the k best documents with a score above zero."""
    scores = bm25_scores(index, query)
    return sorted((i for i, s in enumerate(scores) if s > 0), key=lambda i: (-scores[i], i))[:k]


# ---------------------------------------------------------------- topic heat

def topic_key(subject, topic):
    return norm(subject) + "||" + norm(topic)


def pyq_in_window(years, today=None, span=TOPIC_YEARS):
    today = today or date.today()
    return sum(1 for y in years if today.year - span < y <= today.year)


def topic_stats(clusters, today=None):
    """Per (subject, topic): PYQ clusters, the latest year of each, and the count in the last 10 years.

    A cluster counts once under each of its topics. Practice never counts."""
    out = {}
    for c in clusters:
        if not c["is_pyq"]:
            continue
        latest = max((year_int(o["year"]) or 0 for o in c["occurrences"]), default=0)
        seen = set()
        for subject, topic, *_ in c["tags"]:
            key = topic_key(subject, topic)
            if not norm(topic) or key in seen:
                continue
            seen.add(key)
            entry = out.setdefault(key, {"subject": subject.strip(), "topic": topic.strip(),
                                         "pyq_clusters": 0, "years": []})
            entry["pyq_clusters"] += 1
            if latest:
                entry["years"].append(latest)
    for entry in out.values():
        entry["years"].sort()
        entry["pyq_10y"] = pyq_in_window(entry["years"], today)
    return dict(sorted(out.items()))


# ---------------------------------------------------------------- vectors

def snapshot(repo, revision, files, weights, sha256):
    """Download a pinned model revision once (then use the cache) and check its weights."""
    from pathlib import Path
    from huggingface_hub import snapshot_download

    args = dict(repo_id=repo, revision=revision, allow_patterns=files, token=False)
    try:
        path = Path(snapshot_download(**args, local_files_only=True))
        if not all((path / f).is_file() for f in files):
            raise FileNotFoundError
    except OSError:
        path = Path(snapshot_download(**args, max_workers=2))
    with (path / weights).open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != sha256:
            raise RuntimeError(f"model integrity failure: {repo}")
    return path


class Embedder:
    """BGE-M3 dense vectors on CPU. Downloads the pinned revision once and checks its hash."""

    def __init__(self):
        import torch
        from transformers import AutoModel, AutoTokenizer

        path = snapshot(MODEL, REVISION, MODEL_FILES, "pytorch_model.bin", WEIGHTS_SHA256)
        self.torch = torch
        self.tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True)
        self.model = AutoModel.from_pretrained(path, local_files_only=True,
                                               torch_dtype=torch.float32).eval()

    def __call__(self, texts, batch_size=16):
        import numpy as np

        torch = self.torch
        out = np.zeros((len(texts), DIM), dtype=np.float32)
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))   # less padding
        for start in range(0, len(order), batch_size):
            rows = order[start:start + batch_size]
            batch = self.tokenizer([texts[i] for i in rows], padding=True, truncation=True,
                                   max_length=MAX_TOKENS, return_tensors="pt")
            with torch.inference_mode():
                cls = self.model(**batch).last_hidden_state[:, 0]
            out[rows] = torch.nn.functional.normalize(cls, dim=-1).numpy()
        return out


def near_duplicates(vectors, ids, threshold=NEAR_DUPLICATE, chunk=1024):
    """Pairs of different clusters with cosine >= threshold: [(similarity, id_a, id_b)]."""
    import numpy as np

    v = np.asarray(vectors, dtype=np.float32)
    pairs = []
    for start in range(0, len(v), chunk):
        sims = v[start:start + chunk] @ v.T
        for i, j in zip(*np.nonzero(sims >= threshold)):
            a = start + int(i)
            if a < int(j):
                pair = sorted((ids[a], ids[int(j)]))
                pairs.append((round(float(sims[i, j]), 3), *pair))
    return sorted(pairs, key=lambda p: (-p[0], p[1], p[2]))
