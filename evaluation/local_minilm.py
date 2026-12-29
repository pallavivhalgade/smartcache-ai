"""Generate free local MiniLM vectors for the SmartCache offline diagnostic.

Requires optional onnxruntime, tokenizers and numpy, plus a locally downloaded
ONNX MiniLM model and its tokenizer. No internet or API key is used at runtime.
Use the model's attention-mask mean pooling and L2 normalization.
"""
import argparse
import hashlib
import json
from pathlib import Path

from evaluation.embedding_benchmark import SEEDS, load_cases

MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
VARIANT = "onnx/model_quint8_avx2.onnx"
MODEL_HASH = "b941bf19f1f1283680f449fa6a7336bb5600bdcd5f84d10ddc5cd72218a0fd21"
TOKENIZER_HASH = "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037"


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def generate(model_dir, batch_size=16):
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    model_path = model_dir / "model.onnx"
    tokenizer_path = model_dir / "tokenizer.json"
    if sha256(model_path) != MODEL_HASH or sha256(tokenizer_path) != TOKENIZER_HASH:
        raise ValueError("Model files do not match the pinned MiniLM revision and variant")
    tokenizer = Tokenizer.from_file(str(tokenizer_path))
    tokenizer.enable_truncation(max_length=256)
    tokenizer.enable_padding(pad_id=tokenizer.token_to_id("[PAD]"), pad_token="[PAD]")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(model_path), sess_options=options,
                                   providers=["CPUExecutionProvider"])
    questions = sorted(set(SEEDS) | {c["question"] for c in load_cases()})
    vectors = {}
    for start in range(0, len(questions), batch_size):
        batch = questions[start:start + batch_size]
        enc = tokenizer.encode_batch(batch)
        values = {
            "input_ids": np.array([e.ids for e in enc], dtype=np.int64),
            "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64),
            "token_type_ids": np.array([e.type_ids for e in enc], dtype=np.int64),
        }
        names = {i.name for i in session.get_inputs()}
        if not names.issubset(values):
            raise ValueError(f"Unexpected model inputs: {names}")
        tokens = session.run(["last_hidden_state"], {k: v for k, v in values.items() if k in names})[0]
        mask = values["attention_mask"][..., None].astype(np.float32)
        pooled = (tokens * mask).sum(axis=1) / np.maximum(mask.sum(axis=1), 1)
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        if pooled.shape[1] != 384 or not np.isfinite(pooled).all() or (norms == 0).any():
            raise ValueError("Invalid MiniLM output")
        pooled = pooled / norms
        vectors.update(zip(batch, pooled.tolist()))
    return {
        "model": f"{MODEL_ID}@{REVISION} ({VARIANT})",
        "metadata": {
            "model_sha256": sha256(model_path),
            "tokenizer_sha256": sha256(tokenizer_path),
            "dimensions": 384,
            "pooling": "attention-mask mean + L2 normalization",
            "onnxruntime": ort.__version__,
            "numpy": np.__version__,
            "tokenizers": __import__("tokenizers").__version__,
            "execution": "local CPU; no API calls",
        },
        "vectors": vectors,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("local_minilm_vectors.json"))
    args = parser.parse_args()
    payload = generate(args.model_dir)
    args.output.write_text(json.dumps(payload, indent=2, allow_nan=False), encoding="utf-8")
    print(f"Generated {len(payload['vectors'])} local embeddings. No generation or embedding API calls.")
