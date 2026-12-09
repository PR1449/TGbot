import pickle
import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.model_selection import train_test_split
from sklearn.metrics import accuracy_score, classification_report

DATASET = "dataset_uk.csv"
MODEL = "model.pkl"
MIN_DF = 2
C = 4.0


def build_pipeline() -> Pipeline:
    return Pipeline([
        ("tfidf", TfidfVectorizer(
            lowercase=True,
            ngram_range=(1, 2),
            sublinear_tf=True,
            min_df=MIN_DF,
            max_features=20000,
        )),
        ("clf", LogisticRegression(
            C=C,
            max_iter=1000,
            class_weight="balanced",
            random_state=42,
        )),
    ])


def train(save: bool = True) -> Pipeline:
    df = pd.read_csv(DATASET, sep=";", encoding="utf-8-sig")
    X = df["text"].astype(str).tolist()
    y = df["category"].tolist()
    print(f"Датасет: {len(X)} строк, классы: {sorted(set(y))}")

    # ---- разбиение 60 / 20 / 20 ----
    X_rest, X_test, y_rest, y_test = train_test_split(
        X, y, test_size=0.20, stratify=y, random_state=42)
    X_tr, X_val, y_tr, y_val = train_test_split(
        X_rest, y_rest, test_size=0.50, stratify=y_rest, random_state=42)
    print(f"Обучение: {len(X_tr)} | Валидация: {len(X_val)} | Тест: {len(X_test)}")

    # ---- обучение на 60%, подбор порога на валидации ----
    pipe = build_pipeline().fit(X_tr, y_tr)
    proba_val = pipe.predict_proba(X_val)
    pred_val = pipe.classes_[proba_val.argmax(axis=1)]
    conf_val = proba_val.max(axis=1)

    best_thr, best_acc = 0.20, 0.0
    for thr in np.arange(0.20, 0.65, 0.05):
        correct = ((pred_val == y_val) & (conf_val >= thr)).sum()
        acc = correct / len(y_val)
        if acc >= best_acc:
            best_acc, best_thr = acc, round(float(thr), 2)
    print(f"Лучший порог на валидации: {best_thr} (доля верных ответов {best_acc:.3f})")

    # ---- оценка на тесте ----
    proba_te = pipe.predict_proba(X_test)
    pred_te = pipe.classes_[proba_te.argmax(axis=1)]
    conf_te = proba_te.max(axis=1)
    mask = conf_te >= best_thr
    print(f"Тест: точность {accuracy_score(np.array(y_test)[mask], pred_te[mask]):.3f}, "
          f"отказов {(~mask).sum()}")
    print(classification_report(y_test, pred_te, digits=3))

    # ---- финальная модель на всех данных ----
    final_pipe = build_pipeline().fit(X, y)
    if save:
        with open(MODEL, "wb") as f:
            pickle.dump({
                "model": final_pipe,
                "classes": list(final_pipe.classes_),
                "threshold": best_thr,
            }, f)
        print(f"Сохранено: {MODEL} (порог {best_thr})")
    return final_pipe


if __name__ == "__main__":
    train()
