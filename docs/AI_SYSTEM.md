# CivicLens AI system design

This document explains how CivicLens turns a free-text civic report into a
triage suggestion, how the suggestion is checked, and how the model improves
from staff decisions.

## Pipeline

```mermaid
flowchart TD
    R[New report: title, description, map pin] --> P[Redact personal data<br/>phones, emails, ID numbers, plates]
    P --> L{LLM configured?}
    L -- yes --> C[Claude: structured JSON<br/>category, priority, department,<br/>summary, rationale]
    L -- no / error / refusal --> M[Local classifier<br/>TF-IDF word + char n-grams<br/>+ logistic regression]
    M --> RP[Rule-based priority<br/>hazard terms, vulnerable groups,<br/>nearby duplicates]
    C --> D
    RP --> D[Duplicate search<br/>text + distance + recency]
    D --> S[(AIPrediction log)]
    S --> UI[Staff queue and report detail]
    UI -- staff confirm or correct --> F[(Final category / priority)]
    F --> T[train_model --include-feedback<br/>quality gate on macro-F1]
    T --> M
```

| Step | Code | Notes |
|---|---|---|
| Redaction | `ai_engine/privacy.py` | Applied before any text leaves the app. |
| LLM triage | `ai_engine/llm.py` | Claude with `output_config.format` (JSON schema), so output is always valid JSON in the allowed enums. A 12 s timeout and one retry; any failure returns `None`. Server-side refusal fallback is enabled. |
| Classifier | `ai_engine/classifier.py` | Character n-grams handle typos and romanised Hindi/Gujarati ("paani", "gaddha"). |
| Priority rules | `ai_engine/triage.py` (`rule_priority`) | CRITICAL requires an immediate-hazard term (live wire, open manhole, gas, collapse). |
| Duplicates | `ai_engine/duplicates.py` | Bounding-box prefilter in SQL (1.5 km, 45 days), then `0.55·text + 0.30·proximity + 0.15·recency`. Text similarity must be at least 0.2, so unrelated reports at the same spot are not matched. |
| Logging | `ai_engine/models.py` (`AIPrediction`) | Input, output, model version, latency, duplicates, and the staff's final decision. |
| Monitoring | `ai_engine/insights.py` | Staff agreement rate, review rate, latency, top corrections, hotspots. |

## Human in the loop

* AI output is a **suggestion**. The resident's chosen category is kept; AI
  sets the initial priority and department, and staff can change all three.
* Reports are flagged for review when confidence is low (classifier < 0.30,
  LLM "low"/"medium" < 0.60) or priority is CRITICAL.
* When staff save a report, `record_staff_decision` stores their category and
  priority on the latest prediction. That pair (AI said X, staff decided Y) is
  the labelled data for retraining and for the agreement metric.

## Training and evaluation

```bash
python manage.py train_model --min-macro-f1 0.55          # corpus only
python manage.py train_model --include-feedback --min-macro-f1 0.55
python manage.py evaluate_model --min-macro-f1 0.55       # used in CI
```

* Data: `ai_engine/data/training_corpus.csv`, 198 hand-written examples
  (22 per category) in English and romanised Hindi.
* Evaluation: stratified 5-fold cross-validation, reported as **macro-F1**
  (every category counts equally) with per-class precision/recall and a
  confusion matrix. Current baseline: macro-F1 ≈ 0.60. PUBLIC_SAFETY and
  OTHER are the weakest classes, because both overlap with the others.
* Artifacts: `ai_engine/artifacts/classifier.joblib` and `model_card.json`,
  versioned as `<date>-<dataset hash>`. At runtime the app loads the artifact;
  if it was built with a different scikit-learn version it retrains from the
  corpus into a temp cache instead of failing.
* CI fails the build if macro-F1 drops below the quality gate.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | unset | Turns on LLM triage. Without it the local classifier is used. |
| `CIVICLENS_LLM_MODEL` | `claude-opus-5-5` | Model for triage. |
| `CIVICLENS_LLM_EFFORT` | `low` | Reasoning effort; triage is a short classification task. |
| `CIVICLENS_LLM_ENABLED` | `true` | Set `false` to force the classifier even with a key. |
| `AI_TRIAGE_RATE` | `20/min` | Per-user rate limit on `/api/ai/predict/`. |
| `CIVICLENS_DEMO_MODE` | `true` on Vercel | One-click demo accounts and seeded data. |
| `CIVICLENS_AUTO_MIGRATE` | `true` on Vercel | Apply migrations and seed demo data when an instance starts. |

## Known gaps and next steps

* Corpus is small and hand-written. The feedback loop is the path to real data;
  add a held-out, time-split test set once there are a few hundred reviewed reports.
* Duplicate text similarity uses character TF-IDF. Sentence embeddings with
  pgvector would catch paraphrases that share few words.
* AI calls run inside the request. A task queue (Celery/RQ or Django tasks)
  would keep submission fast if LLM latency grows.
* Photos are not analysed yet; a vision check of the uploaded image is a
  natural next step once durable media storage is configured.
