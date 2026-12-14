"""Поисковая единица — раздел исходного документа."""
import json
from pathlib import Path
from sklearn.feature_extraction.text import TfidfVectorizer

ROOT = Path(__file__).resolve().parent
REGISTRY = {item["id"].upper(): item["id"] for item in
            json.loads((ROOT / "data/equipment_registry.json").read_text(encoding="utf8"))["equipment"]}
records = []
for path in sorted((ROOT / "data/corpus").glob("*.json")):
    doc = json.loads(path.read_text(encoding="utf8"))
    for row in doc["records"]:
        records.append(dict(source=doc["doc_id"], section=row["section"], text=row["text"],
                            equipment=doc["equipment"], title=doc["title"]))
vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True)
index = vectorizer.fit_transform(r["title"] + " " + r["text"] for r in records)


def search(query, code):
    scores = (index @ vectorizer.transform([query]).T).toarray().ravel()
    hits = []
    for i in scores.argsort()[::-1]:
        r = records[i]
        if scores[i] < 0.12 or (r["equipment"] and code not in r["equipment"]):
            continue
        hits.append(dict(source=r["source"], text=r["text"], score=round(float(scores[i]), 3)))
        if len(hits) == 3:
            break
    return hits
