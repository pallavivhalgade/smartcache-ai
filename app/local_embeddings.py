"""Pinned, optional offline ONNX MiniLM encoder. No network access or API keys."""
import hashlib
from functools import lru_cache
from threading import BoundedSemaphore
from pathlib import Path

MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
VARIANT = "onnx/model_quint8_avx2.onnx"
MODEL_HASH = "b941bf19f1f1283680f449fa6a7336bb5600bdcd5f84d10ddc5cd72218a0fd21"
TOKENIZER_HASH = "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037"
VERSION = "minilm-1110a243-avx2-mean-l2-v1"
# Reject overlapping work rather than queue unbounded inference after timeouts.
_GATE = BoundedSemaphore(1)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@lru_cache(maxsize=1)
def load_encoder(model_dir):
    import onnxruntime as ort
    from tokenizers import Tokenizer

    model_dir = Path(model_dir)
    model_path, tokenizer_path = model_dir / "model.onnx", model_dir / "tokenizer.json"
    if sha256(model_path) != MODEL_HASH or sha256(tokenizer_path) != TOKENIZER_HASH:
        raise ValueError("Pinned MiniLM model file mismatch")
    tokenizer = Tokenizer.from_file(str(tokenizer_path))
    tokenizer.enable_truncation(max_length=256)
    tokenizer.enable_padding(pad_id=tokenizer.token_to_id("[PAD]"), pad_token="[PAD]")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(model_path), sess_options=options,
                                   providers=["CPUExecutionProvider"])
    return tokenizer, session


def encode_batch(model_dir, questions):
    import numpy as np
    if not _GATE.acquire(blocking=False):
        raise RuntimeError("Local encoder busy")
    try:
        tokenizer, session = load_encoder(str(Path(model_dir).resolve()))
        enc = tokenizer.encode_batch(questions)
        values = {
            "input_ids": np.array([e.ids for e in enc], dtype=np.int64),
            "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64),
            "token_type_ids": np.array([e.type_ids for e in enc], dtype=np.int64),
        }
        names = {i.name for i in session.get_inputs()}
        if not names.issubset(values):
            raise ValueError("Unexpected model inputs")
        tokens = session.run(["last_hidden_state"], {k: v for k, v in values.items() if k in names})[0]
        mask = values["attention_mask"][..., None].astype(np.float32)
        pooled = (tokens * mask).sum(axis=1) / np.maximum(mask.sum(axis=1), 1)
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        if pooled.shape != (len(questions), 384) or not np.isfinite(pooled).all() or (norms == 0).any():
            raise ValueError("Invalid MiniLM output")
        return (pooled / norms).tolist()
    finally:
        _GATE.release()


def encode_question(model_dir, question):
    return encode_batch(model_dir, [question])[0]
