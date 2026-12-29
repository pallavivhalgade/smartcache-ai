"""Generate free local MiniLM vectors for the SmartCache offline diagnostic.

Requires optional onnxruntime, tokenizers and numpy, plus a locally downloaded
ONNX MiniLM model and its tokenizer. No internet or API key is used at runtime.
Use the model's attention-mask mean pooling and L2 normalization.
"""
import argparse
import json
from pathlib import Path
from evaluation.embedding_benchmark import SEEDS, load_cases
from app.local_embeddings import MODEL_ID, REVISION, VARIANT, sha256, encode_question


def generate(model_dir):
    import numpy as np
    import onnxruntime as ort
    questions = sorted(set(SEEDS) | {c["question"] for c in load_cases()})
    vectors = {question: encode_question(model_dir, question) for question in questions}
    return {
        "model": f"{MODEL_ID}@{REVISION} ({VARIANT})",
        "metadata": {
            "model_sha256": sha256(model_dir / "model.onnx"),
            "tokenizer_sha256": sha256(model_dir / "tokenizer.json"),
            "dimensions": 384,
            "pooling": "attention-mask mean + L2 normalization",
            "onnxruntime": ort.__version__,
            "numpy": np.__version__,
            "tokenizers": __import__("tokenizers").__version__,
            "execution": "local CPU; individual requests; no API calls",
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
