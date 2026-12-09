
import os
import pickle
import pandas as pd

MODEL_FILE = os.path.join(os.path.dirname(__file__), "model.pkl")

CATEGORY_NAMES_RU = {
    "utility_issues": "Коммунальные услуги",
    "billing_questions": "Квитанции и начисления",
    "emergency_situations": "Аварийные ситуации",
    "other": "Вне тематики",
}

THRESHOLD = 0.3

_model = None
_model_threshold = None


def get_model():
    global _model, _model_threshold
    if _model is None:
        with open(MODEL_FILE, "rb") as f:
            bundle = pickle.load(f)
        _model = bundle["model"]
        _model_threshold = bundle.get("threshold", THRESHOLD)
    return _model


def get_threshold() -> float:
    get_model()
    return _model_threshold


def predict_category(text: str) -> tuple[str | None, float]:
    if not text or not text.strip():
        return None, 0.0
    model = get_model()
    proba = model.predict_proba([text.strip()])[0]
    idx = int(proba.argmax())
    cls, conf = model.classes_[idx], float(proba[idx])
    if conf < get_threshold():
        return None, conf
    return cls, conf


def predict_russian(text: str) -> str:
    cls, conf = predict_category(text)
    if cls is None:
        return "не уверена"
    return f"{CATEGORY_NAMES_RU.get(cls, cls)} ({conf:.0%})"


if __name__ == "__main__":
    print(f"Порог из model.pkl: {get_threshold()}")
    df = pd.read_csv(
        os.path.join(os.path.dirname(__file__), "dataset_uk.csv"),
        sep=";", encoding="utf-8-sig",
    )
    
    for cat, group in df.groupby("category"):
        row = group.sample(1, random_state=None).iloc[0]
        print(f"  [{cat}] {row['text']!r}")
        print(f"      -> предсказано: {predict_russian(str(row['text']))}")
