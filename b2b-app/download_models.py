import hashlib
from pathlib import Path
from huggingface_hub import hf_hub_download
from transformers import AutoModel, AutoModelForSeq2SeqLM, AutoTokenizer

# Pinned immutable HuggingFace commit revisions & verified weight SHA-256 digests
NLLB_REPO = "facebook/nllb-200-distilled-600M"
NLLB_REV = "f8d333a098d19b4fd9a8b18f94170487ad3f821d"
NLLB_WEIGHTS_FILE = "pytorch_model.bin"
NLLB_WEIGHTS_SHA256 = "c266c2cfd19758b6d09c1fc31ecdf1e485509035f6b51dfe84f1ada83eefcc42"

EMB_REPO = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
EMB_REV = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
EMB_WEIGHTS_FILE = "model.safetensors"
EMB_WEIGHTS_SHA256 = "eaa086f0ffee582aeb45b36e34cdd1fe2d6de2bef61f8a559a1bbc9bd955917b"


def _verify_file_sha256(path: str, expected_hex: str) -> None:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    actual = h.hexdigest()
    if actual != expected_hex:
        raise RuntimeError(f"Integrity check failed for {path}: expected {expected_hex}, got {actual}")


def main() -> None:
    print(f"1/2: Caching verified NLLB-200-600M ({NLLB_REV[:10]})...")
    nllb_bin = hf_hub_download(repo_id=NLLB_REPO, filename=NLLB_WEIGHTS_FILE, revision=NLLB_REV)
    _verify_file_sha256(nllb_bin, NLLB_WEIGHTS_SHA256)
    AutoTokenizer.from_pretrained(NLLB_REPO, revision=NLLB_REV, trust_remote_code=False)
    AutoModelForSeq2SeqLM.from_pretrained(NLLB_REPO, revision=NLLB_REV, trust_remote_code=False)
    print("    ✅ NLLB-200 SHA-256 verified")

    print(f"2/2: Caching verified MiniLM-L12 ({EMB_REV[:10]})...")
    emb_bin = hf_hub_download(repo_id=EMB_REPO, filename=EMB_WEIGHTS_FILE, revision=EMB_REV)
    _verify_file_sha256(emb_bin, EMB_WEIGHTS_SHA256)
    AutoTokenizer.from_pretrained(EMB_REPO, revision=EMB_REV, trust_remote_code=False)
    AutoModel.from_pretrained(EMB_REPO, revision=EMB_REV, trust_remote_code=False, use_safetensors=True)
    print("    ✅ MiniLM-L12 SHA-256 verified")

    print("ALL VERIFIED MODELS CACHED LOCALLY!")


if __name__ == "__main__":
    main()
