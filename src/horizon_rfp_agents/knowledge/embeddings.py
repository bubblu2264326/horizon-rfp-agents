"""Local CPU embeddings (fastembed / ONNX Runtime) plus a deterministic offline embedder for tests.

No text is sent to an external API: models are downloaded once from Hugging Face and run on CPU.
Default model ``intfloat/multilingual-e5-small`` (384-d, ~100 languages incl. Arabic, MIT) is registered
with fastembed as a custom ONNX model; e5 models expect ``query:`` / ``passage:`` prefixes.
"""

from __future__ import annotations

import hashlib
import re
import threading
from typing import Protocol

import numpy as np

# Models fastembed does not ship in its registry but that publish an ONNX export on Hugging Face.
CUSTOM_MODELS: dict[str, dict] = {
    "intfloat/multilingual-e5-small": {"dim": 384, "model_file": "onnx/model.onnx", "pooling": "mean"},
    "intfloat/multilingual-e5-base": {"dim": 768, "model_file": "onnx/model.onnx", "pooling": "mean"},
}
PREFIXES: dict[str, tuple[str, str]] = {  # (query prefix, passage prefix)
    "intfloat/multilingual-e5-small": ("query: ", "passage: "),
    "intfloat/multilingual-e5-base": ("query: ", "passage: "),
    "intfloat/multilingual-e5-large": ("query: ", "passage: "),
    "BAAI/bge-small-en-v1.5": ("Represent this sentence for searching relevant passages: ", ""),
    "BAAI/bge-base-en-v1.5": ("Represent this sentence for searching relevant passages: ", ""),
}


class Embedder(Protocol):
    name: str
    dim: int

    def embed_documents(self, texts: list[str]) -> np.ndarray: ...

    def embed_query(self, text: str) -> np.ndarray: ...


class HashEmbedder:
    """Feature-hashing bag of words + character trigrams. Deterministic, dependency-free, offline.

    Used by the test-suite and as a fallback when no model can be loaded; quality is far below a neural
    model but it keeps the dense leg of hybrid search well-defined.
    """

    def __init__(self, dim: int = 512):
        self.dim = dim
        self.name = f"hash-{dim}"

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        words = re.findall(r"\w+", text.lower())
        feats = words + [w[i : i + 3] for w in words if len(w) > 3 for i in range(len(w) - 2)]
        for f in feats:
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "little")
            v[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        n = np.linalg.norm(v)
        return v / n if n else v

    def embed_documents(self, texts: list[str]) -> np.ndarray:
        return np.stack([self._vec(t) for t in texts]) if texts else np.zeros((0, self.dim), np.float32)

    def embed_query(self, text: str) -> np.ndarray:
        return self._vec(text)


_LOCK = threading.Lock()
_MODELS: dict[str, object] = {}


class FastEmbedder:
    def __init__(self, model: str, cache_dir: str | None = None, batch_size: int = 32, threads: int | None = None):
        from fastembed import TextEmbedding

        self.name = model
        self.batch_size = batch_size
        with _LOCK:
            if model in CUSTOM_MODELS and model not in {m["model"] for m in TextEmbedding.list_supported_models()}:
                from fastembed.common.model_description import ModelSource, PoolingType

                spec = CUSTOM_MODELS[model]
                TextEmbedding.add_custom_model(
                    model=model,
                    pooling=PoolingType.MEAN if spec["pooling"] == "mean" else PoolingType.CLS,
                    normalization=True,
                    sources=ModelSource(hf=model),
                    dim=spec["dim"],
                    model_file=spec["model_file"],
                )
            key = f"{model}|{cache_dir}"
            if key not in _MODELS:
                _MODELS[key] = TextEmbedding(model_name=model, cache_dir=cache_dir, threads=threads)
        self._m = _MODELS[key]
        self.qp, self.pp = PREFIXES.get(model, ("", ""))
        self.dim = int(self.embed_query("probe").shape[0])

    def embed_documents(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), np.float32)
        vecs = list(self._m.embed([self.pp + t for t in texts], batch_size=self.batch_size))
        return _unit(np.asarray(vecs, dtype=np.float32))

    def embed_query(self, text: str) -> np.ndarray:
        v = next(iter(self._m.embed([self.qp + text])))
        return _unit(np.asarray(v, dtype=np.float32)[None, :])[0]


def _unit(m: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(m, axis=1, keepdims=True)
    n[n == 0] = 1.0
    return m / n


def make_embedder(model: str, cache_dir: str | None = None) -> Embedder:
    if model.startswith("hash"):
        dim = int(model.split("-", 1)[1]) if "-" in model else 512
        return HashEmbedder(dim)
    return FastEmbedder(model, cache_dir=cache_dir)


class Reranker:
    """Local cross-encoder (fastembed TextCrossEncoder). ms-marco-MiniLM-L-6-v2 is ~80 MB, English."""

    def __init__(self, model: str, cache_dir: str | None = None):
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        key = f"rerank|{model}|{cache_dir}"
        with _LOCK:
            if key not in _MODELS:
                _MODELS[key] = TextCrossEncoder(model_name=model, cache_dir=cache_dir)
        self._m = _MODELS[key]
        self.name = model

    def score(self, query: str, docs: list[str]) -> list[float]:
        return [float(s) for s in self._m.rerank(query, docs)] if docs else []
