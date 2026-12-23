"""Local multilingual text embeddings, computed off the event loop."""

import asyncio
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from fastembed import TextEmbedding

from neural_gate.common.core.logger import logger

MODEL_NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
DIMENSIONS = 384
MAX_REMEMBERED = 5_000
THREADS = 2

Vector = np.ndarray


class Embedder:
    """Returns unit vectors, so a dot product is the cosine similarity.

    Recent texts are remembered: topics and earlier conversation turns repeat on every request.
    """

    def __init__(self) -> None:
        self._model: TextEmbedding | None = None
        self._pool = ThreadPoolExecutor(THREADS, thread_name_prefix="embedder")
        self._memory: OrderedDict[str, Vector] = OrderedDict()

    def load(self) -> None:
        """Load the model baked into the image. Without it, callers fall back to exact checks."""
        try:
            self._model = TextEmbedding(MODEL_NAME, threads=1, local_files_only=True)
            self._compute(["warm up"])
        except Exception as exc:
            self._model = None
            logger.error(f"Embedding model unavailable, semantic checks are off: {exc!r}")

    async def embed(self, texts: list[str]) -> list[Vector] | None:
        """Embed texts, or return None if the model is unavailable."""
        if self._model is None:
            return None
        known = {text: self._memory[text] for text in texts if text in self._memory}
        missing = [text for text in dict.fromkeys(texts) if text not in known]
        if missing:
            try:
                vectors = await asyncio.get_running_loop().run_in_executor(self._pool, self._compute, missing)
            except Exception as exc:
                logger.error(f"Embedding failed: {exc!r}")
                return None
            known.update(zip(missing, vectors, strict=True))
        for text, vector in known.items():
            self._memory[text] = vector
            self._memory.move_to_end(text)
        while len(self._memory) > MAX_REMEMBERED:
            self._memory.popitem(last=False)
        return [known[text] for text in texts]

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    def _compute(self, texts: list[str]) -> list[Vector]:
        assert self._model is not None  # noqa: S101 - callers check first
        vectors = [np.asarray(v, dtype=np.float32) for v in self._model.embed(texts)]
        return [v / (np.linalg.norm(v) or 1.0) for v in vectors]
