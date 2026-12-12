import os
import pickle


MODEL_FILE = os.path.join(os.path.dirname(__file__), "model.pkl")
THRESHOLD_DEFAULT = 0.3

CATEGORY_NAMES_RU = {
    "utility_issues": "Коммунальные услуги",
    "billing_questions": "Квитанции и начисления",
    "emergency_situations": "Аварийные ситуации",
    "other": "Вне тематики",
}


_bundle = None


def _load_bundle():
    global _bundle
    if _bundle is None:
        if not os.path.exists(MODEL_FILE):
            raise FileNotFoundError(f"Файл модели не найден: {MODEL_FILE}")
        with open(MODEL_FILE, "rb") as f:
            _bundle = pickle.load(f)
    return _bundle


def get_threshold() -> float:
    return _load_bundle().get("threshold", THRESHOLD_DEFAULT)


def predict_category(text: str) -> tuple[str | None, float]:
    """Возвращает (категория, уверенность). Если уверенность ниже порога — категория None."""
    if not text or not text.strip():
        return None, 0.0

    bundle = _load_bundle()
    model = bundle["model"]
    classes = bundle["classes"]
    threshold = get_threshold()

    proba = model.predict_proba([text.strip()])[0]
    idx = int(proba.argmax())
    cls, conf = classes[idx], float(proba[idx])

    if conf < threshold:
        return None, conf
    return cls, conf


def predict_russian(text: str) -> str:
    cls, conf = predict_category(text)
    if cls is None:
        return "не уверена"
    label = CATEGORY_NAMES_RU.get(cls, cls)
    return f"{label} ({conf:.0%})"
