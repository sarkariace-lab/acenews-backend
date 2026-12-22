"""Steps 2 and 3 of the relevance job: candidates from the index, rerank, topic estimate.

The index lives in the private exam-data repo and is read at run time only.
"""

import json
import os
from collections import Counter
from pathlib import Path

from . import config as C
from . import index as X
from .loader import norm
from .verify import MIN_TERM_CHARS, search_texts, term_pattern

RERANKER = "onnx-community/bge-reranker-v2-m3-ONNX"
RERANKER_REVISION = "6f5ff65298512715a1e669753bc754d2bc8f367b"
RERANKER_WEIGHTS = "onnx/model_int8.onnx"
RERANKER_FILES = [RERANKER_WEIGHTS, "tokenizer.json"]
RERANKER_SHA256 = "912fc1215c2dbff6499700534bd8d31253af01573861abbfc43afd1fab6cce5d"
RERANK_TOKENS = 512


class Index:
    def __init__(self, clusters, vectors, bm25, topics, version):
        if len(vectors) != len(clusters) or bm25["n"] != len(clusters):
            raise ValueError("index_files_disagree")
        self.clusters, self.vectors, self.bm25, self.topics = clusters, vectors, bm25, topics
        self.version = version
        self.texts = search_texts(clusters)


def load_index(path):
    import numpy as np

    path = Path(path)
    meta = json.loads((path / "meta.json").read_text(encoding="utf-8"))
    if (meta["model"]["name"], meta["model"]["revision"]) != (X.MODEL, X.REVISION):
        raise ValueError("index_model_mismatch")
    clusters = [json.loads(line) for line in
                (path / "clusters.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    if [c["cluster_id"] for c in clusters] != meta["cluster_ids"]:
        raise ValueError("index_files_disagree")
    return Index(clusters, np.load(path / "vectors.npy").astype(np.float32),
                 json.loads((path / "bm25.json").read_text(encoding="utf-8")),
                 json.loads((path / "topic_stats.json").read_text(encoding="utf-8")),
                 meta["index_version"])


def dense_top(idx, vector, k):
    import numpy as np

    sims = idx.vectors @ np.asarray(vector, dtype=np.float32)
    return sorted(range(len(sims)), key=lambda i: (-float(sims[i]), i))[:k]


def name_hits(idx, names, cap=C.HIT_CAP):
    """Clusters whose question or answer names a term, alias or concept. PYQ first."""
    pats = [term_pattern(n) for n in names if len(norm(n)) >= MIN_TERM_CHARS]
    if not pats:
        return []
    found = [i for i, text in enumerate(idx.texts) if any(p.search(text) for p in pats)]
    return sorted(found, key=lambda i: (not idx.clusters[i]["is_pyq"], i))[:cap]


def candidates(idx, article_vector, name_vectors, query, names, pool=None):
    """Union of name hits, dense top 30, dense top 10 per name and BM25 top 20, without repeats.

    The reranker is the slow step, so at most `pool` go on: PYQs that name a term first,
    then the rest by closeness to the article vector."""
    import numpy as np

    pool = pool or C.RERANK_POOL
    hits = name_hits(idx, names)
    groups = [hits, dense_top(idx, article_vector, C.DENSE_TOP)]
    groups += [dense_top(idx, v, C.TERM_TOP) for v in name_vectors]
    groups.append(X.bm25_top(idx.bm25, query, C.BM25_TOP))
    seen, out = set(), []
    for group in groups:
        for i in group:
            if i not in seen:
                seen.add(i)
                out.append(i)
    sims = idx.vectors @ np.asarray(article_vector, dtype=np.float32)
    named = {i for i in hits if idx.clusters[i]["is_pyq"]}
    return sorted(out, key=lambda i: (i not in named, -float(sims[i]), i))[:pool]


def rerank_query(c):
    return f"{c['question_en']}\nAnswer: {c['answer_en']}"


def topic_estimate(idx, ranked, minimum=C.TOPIC_MIN_SCORE):
    """Most common (subject, topic) among candidates scoring >= minimum, with its PYQ heat.

    ranked: [(position, score)]. Ties go to the higher best score, then the name."""
    votes, best, names = Counter(), {}, {}
    for i, s in ranked:
        if s < minimum:
            continue
        keys = {}
        for subject, topic, *_ in idx.clusters[i]["tags"]:
            if norm(topic):
                keys.setdefault(X.topic_key(subject, topic), (subject, topic))
        for key, name in keys.items():
            votes[key] += 1
            best[key] = max(best.get(key, 0.0), s)
            names.setdefault(key, name)
    if not votes:
        return None
    key = min(votes, key=lambda k: (-votes[k], -best[k], k))
    stats = idx.topics.get(key, {})
    subject, topic = names[key]
    return {"subject": subject.strip(), "topic": topic.strip(), "votes": votes[key],
            "pyq_10y": stats.get("pyq_10y", 0), "years": stats.get("years", [])}


class Reranker:
    """bge-reranker-v2-m3, int8 ONNX on CPU. Scores are sigmoid(logit) in 0..1."""

    def __init__(self, threads=None):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        path = X.snapshot(RERANKER, RERANKER_REVISION, RERANKER_FILES, RERANKER_WEIGHTS,
                          RERANKER_SHA256)
        self.tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=RERANK_TOKENS, strategy="only_second")
        pad = self.tokenizer.token_to_id("<pad>")
        self.tokenizer.enable_padding(pad_id=pad, pad_token="<pad>")
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads or int(os.getenv("ACENEWS_CPU_THREADS", "2"))
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(path / RERANKER_WEIGHTS), options,
                                            providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.session.get_inputs()}

    def __call__(self, queries, passage, batch_size=8):
        import numpy as np

        scores = []
        for start in range(0, len(queries), batch_size):
            enc = self.tokenizer.encode_batch([(q, passage) for q in queries[start:start + batch_size]])
            feed = {"input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                    "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64)}
            if "token_type_ids" in self.inputs:
                feed["token_type_ids"] = np.zeros_like(feed["input_ids"])
            logits = self.session.run(None, feed)[0].reshape(-1)
            scores.extend((1 / (1 + np.exp(-logits))).tolist())
        return scores
