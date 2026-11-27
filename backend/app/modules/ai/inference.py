"""Local model inference (no external AI services; ticket text never leaves the server).

Models (pretrained, NOT fine-tuned on company data - see docs/AI.md):
  * Sentiment: cardiffnlp/twitter-roberta-base-sentiment-latest (RoBERTa), ONNX int8 export.
  * Category (cold start): typeform/distilbert-base-uncased-mnli (DistilBERT) used as a
    zero-shot classifier over the organisation's own configured categories, ONNX int8 export.

Category predictions are combined with a model trained on the organisation's own
historical tickets (see classifier.py). If a model file is missing or fails, a
transparent keyword fallback is used and recorded as such on every prediction.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.config import get_settings

log = logging.getLogger("propdesk.ai")

SENTIMENT_DIR = "sentiment-roberta"
ZEROSHOT_DIR = "zeroshot-distilbert"
SENTIMENT_VERSION = "twitter-roberta-base-sentiment-latest (int8 onnx)"
ZEROSHOT_VERSION = "distilbert-base-uncased-mnli (int8 onnx)"


def _softmax(x: np.ndarray, axis: int = -1) -> np.ndarray:
    e = np.exp(x - x.max(axis=axis, keepdims=True))
    return e / e.sum(axis=axis, keepdims=True)


class _OnnxTextModel:
    def __init__(self, folder: Path, max_len: int):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        self.session = ort.InferenceSession(str(folder / "onnx" / "model_quantized.onnx"), sess_options=opts,
                                            providers=["CPUExecutionProvider"])
        self.input_names = {i.name for i in self.session.get_inputs()}
        tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
        pad_token = "<pad>" if tok.token_to_id("<pad>") is not None else "[PAD]"
        tok.enable_padding(pad_id=tok.token_to_id(pad_token), pad_token=pad_token)
        tok.enable_truncation(max_length=max_len)
        self.tok = tok
        self.lock = threading.Lock()  # tokenizer padding state is shared

    def logits(self, encodings) -> np.ndarray:
        ids = np.array([e.ids for e in encodings], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encodings], dtype=np.int64)
        feeds = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in self.input_names:
            feeds["token_type_ids"] = np.array([e.type_ids for e in encodings], dtype=np.int64)
        return self.session.run(None, feeds)[0]


@dataclass
class SentimentResult:
    label: str          # Positive | Neutral | Negative
    confidence: float
    score: float        # P(positive) - P(negative), in -1..1
    method: str
    version: str


@dataclass
class ZeroShotResult:
    probs: dict[str, float]
    method: str
    version: str


_lock = threading.Lock()
_sentiment: _OnnxTextModel | None = None
_zeroshot: _OnnxTextModel | None = None
_failed: set[str] = set()


def _load(name: str):
    global _sentiment, _zeroshot
    if not get_settings().ai_enabled or name in _failed:
        return None
    with _lock:
        existing = _sentiment if name == SENTIMENT_DIR else _zeroshot
        if existing is not None:
            return existing
        folder = get_settings().models_dir / name
        try:
            m = _OnnxTextModel(folder, max_len=256 if name == SENTIMENT_DIR else 160)
        except Exception as e:  # noqa: BLE001
            log.error("Could not load model %s from %s: %s. Using keyword fallback.", name, folder, e)
            _failed.add(name)
            return None
        if name == SENTIMENT_DIR:
            _sentiment = m
        else:
            _zeroshot = m
        return m


def models_status() -> dict[str, bool]:
    return {"sentiment": _load(SENTIMENT_DIR) is not None, "category": _load(ZEROSHOT_DIR) is not None}


# --- Sentiment -------------------------------------------------------------
_NEG = re.compile(r"\b(not|no|never|again|still|angry|upset|unacceptable|frustrat\w*|worst|terrible|pathetic|horrible|disgust\w*|"
                  r"fed up|complain\w*|third time|second time|ignored|nobody|useless|delay\w*|waiting|unsafe|scared|smell\w*|leak\w*|broken)\b", re.I)
_POS = re.compile(r"\b(thank\w*|appreciat\w*|great|happy|good|excellent|quick\w*|resolved|fixed|helpful|satisfied|wonderful)\b", re.I)


def _lexicon_sentiment(text: str) -> SentimentResult:
    neg, pos = len(_NEG.findall(text)), len(_POS.findall(text))
    total = neg + pos
    score = 0.0 if total == 0 else (pos - neg) / total
    label = "Negative" if score <= -0.34 else "Positive" if score >= 0.34 else "Neutral"
    conf = 0.5 if total == 0 else min(0.85, 0.5 + 0.1 * total)
    return SentimentResult(label, round(conf, 3), round(score, 3), "keyword-fallback", "lexicon v1")


def sentiment_batch(texts: list[str]) -> list[SentimentResult]:
    texts = [t.strip()[:2000] or "." for t in texts]
    model = _load(SENTIMENT_DIR)
    if model is None:
        return [_lexicon_sentiment(t) for t in texts]
    try:
        with model.lock:
            enc = model.tok.encode_batch(texts)
            logits = model.logits(enc)
        probs = _softmax(logits)  # order: negative, neutral, positive
        out = []
        for p in probs:
            i = int(p.argmax())
            out.append(SentimentResult(("Negative", "Neutral", "Positive")[i], round(float(p[i]), 3), round(float(p[2] - p[0]), 3),
                                       "roberta-sentiment", SENTIMENT_VERSION))
        return out
    except Exception as e:  # noqa: BLE001
        log.exception("Sentiment inference failed: %s", e)
        return [_lexicon_sentiment(t) for t in texts]


def sentiment(text: str) -> SentimentResult:
    return sentiment_batch([text])[0]


# --- Zero-shot categorisation ------------------------------------------------
def zero_shot(text: str, labels: dict[str, str]) -> ZeroShotResult | None:
    """labels: key -> natural-language hypothesis. Returns a probability per key, or None if unavailable."""
    model = _load(ZEROSHOT_DIR)
    if model is None or not labels:
        return None
    keys = list(labels)
    premise = text.strip()[:1500] or "."
    try:
        t0 = time.perf_counter()
        with model.lock:
            enc = model.tok.encode_batch([(premise, labels[k]) for k in keys])
            logits = model.logits(enc)  # [entailment, neutral, contradiction]
        entail = logits[:, 0]
        probs = _softmax(entail)
        log.debug("zero-shot %d labels in %.0f ms", len(keys), (time.perf_counter() - t0) * 1000)
        return ZeroShotResult({k: float(p) for k, p in zip(keys, probs)}, "zero-shot", ZEROSHOT_VERSION)
    except Exception as e:  # noqa: BLE001
        log.exception("Zero-shot inference failed: %s", e)
        return None


def keyword_scores(text: str, labels: dict[str, list[str]]) -> dict[str, float]:
    """Fallback: share of a label's words that appear in the text."""
    words = set(re.findall(r"[a-z]{3,}", text.lower()))
    raw = {k: sum(1 for w in vocab if w in words) for k, vocab in labels.items()}
    total = sum(raw.values())
    if total == 0:
        return {k: 1 / len(labels) for k in labels} if labels else {}
    return {k: v / total for k, v in raw.items()}
