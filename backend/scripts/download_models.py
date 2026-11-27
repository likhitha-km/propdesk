"""Downloads the two pretrained language models (ONNX, int8) used for local analysis.

    python -m scripts.download_models

Files go to backend/models/ (about 190 MB). Ticket text is never sent anywhere: the models run
on the PropDesk server. Sources (Hugging Face, ONNX exports of the public models):
  * Xenova/twitter-roberta-base-sentiment-latest  <- cardiffnlp/twitter-roberta-base-sentiment-latest
  * Xenova/distilbert-base-uncased-mnli           <- typeform/distilbert-base-uncased-mnli
If the files are missing, PropDesk still works and uses a transparent keyword fallback.
"""
from huggingface_hub import hf_hub_download

from app.config import get_settings

MODELS = {"sentiment-roberta": "Xenova/twitter-roberta-base-sentiment-latest", "zeroshot-distilbert": "Xenova/distilbert-base-uncased-mnli"}


def main() -> None:
    root = get_settings().models_dir
    for folder, repo in MODELS.items():
        for f in ("onnx/model_quantized.onnx", "tokenizer.json", "config.json"):
            path = hf_hub_download(repo, f, local_dir=root / folder)
            print("ok", path)


if __name__ == "__main__":
    main()
