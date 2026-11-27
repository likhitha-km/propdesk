"""Category classification.

Two signals are combined:
  1. An organisation-specific model trained on that organisation's own labelled
     tickets (imported history plus staff-confirmed / corrected tickets):
     TF-IDF word + character n-grams -> logistic regression, predicting the
     sub-category. Trained in-house with scikit-learn; stored in the customer's
     own database.
  2. Zero-shot DistilBERT-MNLI over the organisation's configured categories and
     their descriptions (works from day one, before any history exists).

If neither is available a keyword fallback is used. The method actually used is
recorded on every prediction.
"""
from __future__ import annotations

import io
import pickle
import re
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np

from app.modules.ai import inference

MIN_TRAINING_SAMPLES = 20


@dataclass
class CategoryNode:
    id: int
    name: str
    description: str
    parent_id: int | None


@dataclass
class Classification:
    category_id: int | None
    subcategory_id: int | None
    confidence: float           # probability of the top-level category
    sub_confidence: float
    alternatives: list[dict] = field(default_factory=list)
    method: str = ""
    version: str = ""


def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()


def leaf_nodes(nodes: list[CategoryNode]) -> list[CategoryNode]:
    """Sub-categories, plus top-level categories that have no sub-categories."""
    parents = {n.parent_id for n in nodes if n.parent_id}
    return [n for n in nodes if n.parent_id is not None or n.id not in parents]


def _hypothesis(n: CategoryNode, by_id: dict[int, CategoryNode]) -> str:
    if n.description:
        return f"This is about {n.description.rstrip('.')}."
    parent = by_id.get(n.parent_id) if n.parent_id else None
    return f"This is about {n.name.lower()}" + (f" ({parent.name.lower()})." if parent else ".")


# --- Organisation model ---------------------------------------------------------
def _pipeline():
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import FeatureUnion, Pipeline
    from sklearn.feature_extraction.text import TfidfVectorizer
    return Pipeline([
        ("features", FeatureUnion([
            ("words", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, min_df=1)),
            ("chars", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, min_df=1)),
        ])),
        ("clf", LogisticRegression(C=20.0, max_iter=3000)),
    ])


@dataclass
class TrainResult:
    payload: bytes
    samples: int
    classes: int
    accuracy: float | None
    sub_accuracy: float | None
    notes: str


WEIGHTS = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)
NEAR_MATCH = 0.85  # cosine similarity treated as "the same wording as an earlier ticket"


def train(texts: list[str], sub_ids: list[int], parent_of: dict[int, int], zero_shot_probs: list[dict[int, float]] | None) -> TrainResult | None:
    """Trains on the organisation's labelled tickets.

    The weight given to this model versus zero-shot is chosen by accuracy on held-out
    tickets, with tickets of identical wording kept together (GroupKFold), so neither the
    weight nor the reported accuracy is inflated by repeated complaints. With little
    history the chosen weight is 0 and the organisation model only contributes
    exact/near-identical wording matches.
    """
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.model_selection import GroupKFold

    if len(texts) < MIN_TRAINING_SAMPLES or len(set(sub_ids)) < 2:
        return None
    X = np.array(texts, dtype=object)
    y = np.array(sub_ids)
    groups = np.array([hash(normalise(t)) for t in texts])
    n_groups = len(set(groups.tolist()))
    labels = sorted(set(sub_ids) | {k for zp in (zero_shot_probs or []) for k in zp})
    idx = {c: i for i, c in enumerate(labels)}
    Z = np.zeros((len(texts), len(labels)))
    for i, zp in enumerate(zero_shot_probs or []):
        for c, p in zp.items():
            Z[i, idx[c]] = p
    has_zs = zero_shot_probs is not None and len(zero_shot_probs) == len(texts)
    weight, acc, sub_acc, notes = 1.0, None, None, ""
    if n_groups >= 5:
        k = min(5, n_groups)
        hits = {w: [0, 0] for w in WEIGHTS}
        total = 0
        for tr, te in GroupKFold(n_splits=k).split(X, y, groups):
            if len(set(y[tr].tolist())) < 2:
                continue
            m = _pipeline().fit(X[tr], y[tr])
            P = np.zeros((len(te), len(labels)))
            for j, c in enumerate(m.classes_):
                P[:, idx[int(c)]] = m.predict_proba(X[te])[:, j]
            total += len(te)
            for w in (WEIGHTS if has_zs else (1.0,)):
                pred = [labels[i] for i in (w * P + (1 - w) * Z[te]).argmax(1)]
                hits[w][0] += sum(1 for p, t in zip(pred, y[te]) if p == t)
                hits[w][1] += sum(1 for p, t in zip(pred, y[te]) if parent_of.get(p, p) == parent_of.get(int(t), int(t)))
        if total:
            weight = max(hits, key=lambda w: (hits[w][1], hits[w][0], -w)) if has_zs else 1.0
            sub_acc, acc = hits[weight][0] / total, hits[weight][1] / total
            notes = (f"Measured on {total} past tickets held out in {k} rounds; tickets with identical wording never appear on both sides. "
                     f"Weight given to your history: {int(weight * 100)}%"
                     + (" (not enough varied history yet; repeated wording is still recognised)." if weight == 0 else "."))
    model = _pipeline().fit(X, y)
    nn_vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True).fit(X)
    buf = io.BytesIO()
    pickle.dump({"model": model, "classes": [int(c) for c in model.classes_], "weight": weight, "nn_vec": nn_vec,
                 "nn_matrix": nn_vec.transform(X), "nn_labels": [int(v) for v in y]}, buf)
    return TrainResult(buf.getvalue(), len(texts), len(set(sub_ids)), acc, sub_acc, notes)


_loaded: dict[tuple[str, int], dict] = {}


def load_payload(cache_key: tuple[str, int], payload: bytes) -> dict:
    # Payloads are produced only by train() above and stored in the customer's own database.
    if cache_key not in _loaded:
        _loaded.clear() if len(_loaded) > 64 else None
        _loaded[cache_key] = pickle.loads(payload)  # noqa: S301 - trusted, self-produced
    return _loaded[cache_key]


# --- Prediction -----------------------------------------------------------------------
def classify(text: str, nodes: list[CategoryNode], org_model: dict | None, org_model_accuracy: float | None = None) -> Classification:
    by_id = {n.id: n for n in nodes}
    leaves = leaf_nodes(nodes)
    if not leaves:
        return Classification(None, None, 0.0, 0.0, method="no-categories")
    leaf_ids = [n.id for n in leaves]
    probs: dict[int, float] = defaultdict(float)
    methods: list[str] = []
    versions: list[str] = []

    org_probs: dict[int, float] = {}
    near: tuple[int, float] | None = None
    if org_model:
        try:
            p = org_model["model"].predict_proba([text])[0]
            org_probs = {cid: float(v) for cid, v in zip(org_model["classes"], p) if cid in by_id}
            sims = (org_model["nn_matrix"] @ org_model["nn_vec"].transform([text]).T).toarray().ravel()
            j = int(sims.argmax())
            if sims[j] >= NEAR_MATCH and org_model["nn_labels"][j] in by_id:
                near = (org_model["nn_labels"][j], float(sims[j]))
        except Exception:  # noqa: BLE001
            org_probs = {}
    zs = inference.zero_shot(text, {str(n.id): _hypothesis(n, by_id) for n in leaves})
    zs_probs = {int(k): v for k, v in zs.probs.items()} if zs else {}
    w = float(org_model.get("weight", 0.6)) if org_model else 0.0

    if near:
        # Same wording as an earlier ticket of this organisation: follow how that ticket was categorised.
        cid, sim = near
        for c in leaf_ids:
            probs[c] = (1 - sim) * zs_probs.get(c, 0.0) + (sim if c == cid else 0.0)
        methods, versions = ["matches-earlier-ticket"] + (["zero-shot"] if zs_probs else []), ["org history"] + ([zs.version] if zs else [])
    elif org_probs and zs_probs and w > 0:
        for cid in leaf_ids:
            probs[cid] = w * org_probs.get(cid, 0.0) + (1 - w) * zs_probs.get(cid, 0.0)
        methods, versions = ["organisation-history-model", "zero-shot"], ["org model", zs.version]
    elif zs_probs:
        probs.update(zs_probs)
        methods, versions = ["zero-shot"], [zs.version]
    elif org_probs:
        probs.update(org_probs)
        methods, versions = ["organisation-history-model"], ["org model"]
    else:
        vocab = {str(n.id): re.findall(r"[a-z]{3,}", f"{n.name} {n.description} {by_id[n.parent_id].name if n.parent_id else ''}".lower())
                 for n in leaves}
        probs.update({int(k): v for k, v in inference.keyword_scores(text, vocab).items()})
        methods, versions = ["keyword-fallback"], ["keywords v1"]

    top_level: dict[int, float] = defaultdict(float)
    for cid, p in probs.items():
        n = by_id[cid]
        top_level[n.parent_id or n.id] += p
    ranked_cat = sorted(top_level.items(), key=lambda kv: kv[1], reverse=True)
    cat_id, cat_p = ranked_cat[0]
    subs = {cid: p for cid, p in probs.items() if by_id[cid].parent_id == cat_id}
    sub_id, sub_p = (max(subs.items(), key=lambda kv: kv[1]) if subs else (None, 0.0))
    alternatives = [{"category_id": c, "name": by_id[c].name, "confidence": round(p, 3)} for c, p in ranked_cat[:3]]
    return Classification(cat_id, sub_id, round(cat_p, 3), round(sub_p / cat_p if cat_p else 0.0, 3), alternatives,
                          "+".join(methods), " / ".join(versions))
