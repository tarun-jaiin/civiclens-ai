"""Versioned text classifier for civic report categories.

Training is an offline step (``python manage.py train_model``) that writes a
joblib artifact plus a JSON model card. At runtime the web process only loads
the artifact. If the artifact is missing or was built with an incompatible
scikit-learn version, the classifier retrains from the bundled corpus into a
writable cache directory so the app never fails closed.
"""

import csv
import hashlib
import json
import logging
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import sklearn
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, confusion_matrix, f1_score
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import FeatureUnion, Pipeline

logger = logging.getLogger(__name__)

APP_DIR = Path(__file__).resolve().parent
CORPUS_PATH = APP_DIR / "data" / "training_corpus.csv"
ARTIFACT_DIR = APP_DIR / "artifacts"
ARTIFACT_PATH = ARTIFACT_DIR / "classifier.joblib"
MODEL_CARD_PATH = ARTIFACT_DIR / "model_card.json"
RUNTIME_CACHE_PATH = Path(
    os.environ.get(
        "AI_MODEL_CACHE_PATH",
        str(Path(tempfile.gettempdir()) / "civiclens-classifier.joblib"),
    )
)

LABELS = [
    "ROAD_DAMAGE",
    "GARBAGE",
    "WATER_LEAKAGE",
    "WATER_SUPPLY",
    "STREETLIGHT",
    "TRAFFIC_SIGNALS",
    "DRAINAGE",
    "PUBLIC_SAFETY",
    "OTHER",
]
# With nine classes a correct top label often has ~0.3 probability; below
# this the runner-up is usually close and a person should check.
REVIEW_THRESHOLD = 0.3


def load_corpus(path=CORPUS_PATH):
    with open(path, newline="", encoding="utf-8") as handle:
        rows = [
            (row["category"].strip(), row["text"].strip())
            for row in csv.DictReader(handle)
            if row.get("text", "").strip()
        ]
    unknown = {label for label, _ in rows} - set(LABELS)
    if unknown:
        raise ValueError(f"Corpus contains unknown labels: {sorted(unknown)}")
    return rows


def build_pipeline():
    """Word n-grams capture vocabulary; character n-grams make the model robust
    to typos and romanised Hindi/Gujarati spellings ("paani", "gaddha")."""
    features = FeatureUnion(
        [
            (
                "word",
                TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, stop_words="english"),
            ),
            ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True)),
        ]
    )
    return Pipeline(
        [
            ("features", features),
            ("clf", LogisticRegression(max_iter=3000, class_weight="balanced")),
        ]
    )


def _dataset_hash(rows):
    digest = hashlib.sha256()
    for label, text in rows:
        digest.update(f"{label}\t{text}\n".encode("utf-8"))
    return digest.hexdigest()[:12]


def train_and_evaluate(rows, folds=5, seed=42):
    """Cross-validated evaluation followed by a final fit on all rows."""
    labels = [label for label, _ in rows]
    texts = [text for _, text in rows]
    min_class = min(labels.count(label) for label in set(labels))
    folds = max(2, min(folds, min_class))

    splitter = StratifiedKFold(n_splits=folds, shuffle=True, random_state=seed)
    cv_predictions = cross_val_predict(build_pipeline(), texts, labels, cv=splitter)
    report = classification_report(
        labels, cv_predictions, labels=LABELS, output_dict=True, zero_division=0
    )
    metrics = {
        "evaluation": f"stratified {folds}-fold cross-validation",
        "macro_f1": round(float(f1_score(labels, cv_predictions, average="macro")), 4),
        "accuracy": round(float(report["accuracy"]), 4),
        "per_class": {
            label: {
                "precision": round(report[label]["precision"], 4),
                "recall": round(report[label]["recall"], 4),
                "f1": round(report[label]["f1-score"], 4),
                "support": int(report[label]["support"]),
            }
            for label in LABELS
        },
        "confusion_matrix": confusion_matrix(labels, cv_predictions, labels=LABELS).tolist(),
    }

    model = build_pipeline().fit(texts, labels)
    dataset_hash = _dataset_hash(rows)
    trained_at = datetime.now(timezone.utc)
    card = {
        "model_name": "civiclens-category-classifier",
        "version": f"{trained_at:%Y%m%d}-{dataset_hash}",
        "trained_at": trained_at.isoformat(timespec="seconds"),
        "algorithm": "TF-IDF (word 1-2 + char 2-5 grams) + Logistic Regression",
        "sklearn_version": sklearn.__version__,
        "training_examples": len(rows),
        "dataset_hash": dataset_hash,
        "labels": LABELS,
        "review_threshold": REVIEW_THRESHOLD,
        "metrics": metrics,
        "intended_use": "Advisory category suggestion for civic reports; staff make the final decision.",
        "limitations": (
            "Training corpus is hand-written and small; staff-confirmed labels from "
            "production are merged in on retraining. Not validated for any city's real traffic."
        ),
    }
    return model, card


class ComplaintClassifier:
    """Thread-safe, lazily loaded classifier shared by the web process."""

    _lock = threading.Lock()
    _cache = {}

    def __init__(self, artifact_path=ARTIFACT_PATH, cache_path=RUNTIME_CACHE_PATH):
        self.artifact_path = Path(artifact_path)
        self.cache_path = Path(cache_path)
        self.label_map = LABELS

    # -- persistence -------------------------------------------------------
    def save(self, model, card, path=None):
        path = Path(path or self.artifact_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump({"model": model, "card": card}, path)
        if path == ARTIFACT_PATH:
            MODEL_CARD_PATH.write_text(json.dumps(card, indent=2) + "\n", encoding="utf-8")

    def _load_payload(self, path):
        if not path.exists():
            return None
        try:
            payload = joblib.load(path)
        except Exception:  # corrupted or incompatible pickle
            logger.warning("Could not load classifier artifact at %s", path, exc_info=True)
            return None
        card = payload.get("card", {})
        if card.get("labels") != LABELS or card.get("sklearn_version") != sklearn.__version__:
            logger.info("Artifact %s is stale for this runtime; ignoring it.", path)
            return None
        return payload

    def _resolve(self):
        key = str(self.artifact_path)
        if key in self._cache:
            return self._cache[key]
        with self._lock:
            if key in self._cache:
                return self._cache[key]
            payload = self._load_payload(self.artifact_path) or self._load_payload(self.cache_path)
            if payload is None:
                logger.info("Training classifier at runtime from bundled corpus.")
                model, card = train_and_evaluate(load_corpus())
                card["trained_at_runtime"] = True
                payload = {"model": model, "card": card}
                try:
                    self.save(model, card, self.cache_path)
                except OSError:
                    logger.warning("Classifier cache path is not writable.", exc_info=True)
            self._cache[key] = payload
            return payload

    @classmethod
    def reset_cache(cls):
        cls._cache.clear()

    # -- public API --------------------------------------------------------
    @property
    def card(self):
        return self._resolve()["card"]

    def predict(self, text):
        model = self._resolve()["model"]
        probabilities = model.predict_proba([text])[0]
        order = np.argsort(probabilities)[::-1]
        classes = model.classes_
        confidence = float(probabilities[order[0]])
        return {
            "category": str(classes[order[0]]),
            "confidence": round(confidence, 4),
            "needs_human_review": confidence < REVIEW_THRESHOLD,
            "alternatives": [
                {"category": str(classes[index]), "confidence": round(float(probabilities[index]), 4)}
                for index in order[1:3]
            ],
            "model_version": self.card["version"],
        }
