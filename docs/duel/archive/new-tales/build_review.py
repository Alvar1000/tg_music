"""Собирает форму вычитки новых баек, не меняя игровой контент."""

import argparse
import hashlib
import json
from pathlib import Path


ARCHIVE = Path(__file__).resolve().parent
ROOT = ARCHIVE.parents[3]


def project_path(value):
    path = (ROOT / value).resolve()
    if not path.is_relative_to(ROOT):
        raise ValueError("Путь должен находиться внутри tg_music")
    return path


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def build(draft_path, output):
    pool_path = ROOT / "content/duel_tales.json"
    pool, draft = load(pool_path), load(draft_path)
    state = load(ARCHIVE / "editorial-state.json")
    names = {}
    dictionary = load(ROOT / "content/duel_dictionary.json")
    for entry in dictionary["artists"] + dictionary["people"]:
        names[entry["key"]] = entry["name"]
    for filename in ("tournament_bands.json", "tournament_quals_80s.json"):
        roster = load(ROOT / "content" / filename)
        for band in roster if isinstance(roster, list) else roster["bands"]:
            names[band["key"]] = band["display"]
    for source in (pool, draft):
        for entry in source.get("people", []) + source.get("extra_bands", []):
            names[entry["key"]] = entry["name"]

    used = {t["id"] for t in pool["tales"]} | set(state["retired_ids"])
    seen, candidates = set(), []
    for tale in draft["tales"]:
        number = tale["id"]
        if type(number) is not int or number < 1 or number in used or number in seen:
            raise ValueError(f"Недопустимый или занятый номер: {number}")
        seen.add(number)
        if tale["ask"] not in ("who", "band"):
            raise ValueError(f"№ {number}: неверное поле ask")
        if tale.get("band_only") and tale.get("person_only"):
            raise ValueError(f"№ {number}: несовместимые ограничения ответа")
        for key in [tale["answer"]] + tale.get("also", []):
            if key not in names:
                raise ValueError(f"№ {number}: неизвестный ключ {key}")
        if not tale["text"].strip() or not tale["reveal"].strip():
            raise ValueError(f"№ {number}: нужны текст и развязка")
        if not tale["sources"] or not all(
            str(s.get("url", "")).startswith("https://") for s in tale["sources"]
        ):
            raise ValueError(f"№ {number}: нужны интернет-источники с HTTPS")
        candidates.append({"id": number, "tale": tale,
                           "answer_name": names[tale["answer"]],
                           "new_text": True, "on_hold": True})

    source_hash = hashlib.sha256(pool_path.read_bytes()).hexdigest()
    draft_hash = hashlib.sha256(draft_path.read_bytes()).hexdigest()
    data = {"audit_id": f"new-tales-{source_hash[:12]}-{draft_hash[:12]}",
            "source_sha256": source_hash, "source_count": len(pool["tales"]),
            "draft_file": str(draft_path.relative_to(ROOT)),
            "draft_sha256": draft_hash, "candidates": candidates}
    template = (ARCHIVE / "review-template.html").read_text(encoding="utf-8")
    if template.count("__REVIEW_DATA__") != 1:
        raise ValueError("В шаблоне должен быть один маркер данных")
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = template.replace("__REVIEW_DATA__", payload)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as file:
        file.write(html)
    print(f"Готово: {output.relative_to(ROOT)}; карточек: {len(candidates)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("draft", help="JSON с новыми байками, относительно корня проекта")
    parser.add_argument("--output", default="docs/duel/new-tales-review.html")
    args = parser.parse_args()
    try:
        build(project_path(args.draft), project_path(args.output))
    except (ValueError, KeyError, OSError) as error:
        parser.exit(1, f"Ошибка: {error}\n")
