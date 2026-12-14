# -*- coding: utf-8 -*-
"""Скаут трендов: смотрит топ YouTube RU «Животные» и поднимает
похожие темы из банка в начало очереди. Только официальный API."""
KEYWORDS = {
    "cats": ["кот", "кошк", "котэ", "котик", "котят", "cat", "kitten"],
    "dogs": ["собак", "пёс", "песик", "щенок", "щенят", "хаски", "dog", "puppy"],
    "rodents": ["хомяк", "крыс", "морск свинк", "грызун", "хорёк", "хорек", "hamster"],
    "birds": ["попуга", "ворон", "сова", "пингвин", "утк", "гус", "голуб", "птиц",
              "parrot", "owl"],
    "wild": ["енот", "выдр", "панд", "лис", "капибар", "белк", "ёж", "еж", "сурикат",
             "ленив", "коал", "тюлен", "осьминог", "raccoon", "panda", "fox",
             "capybara"],
    "farm": ["коз", "свин", "лошад", "коров", "кур", "goat", "pig", "horse"],
}


def reorder_topics(data, youtube_service, log=print):
    """Переставляет неиспользованные темы: трендовые категории — вперёд."""
    unused = [t for t in data["topics"] if not t.get("used")]
    if not unused:
        return data
    try:
        resp = youtube_service.videos().list(
            chart="mostPopular", regionCode="RU", videoCategoryId="15",
            part="snippet,statistics", maxResults=25).execute()
    except Exception as e:
        log(f"Скаут: тренды недоступны ({e}), идём по обычной очереди")
        return data
    scores = {cat: 0 for cat in KEYWORDS}
    for v in resp.get("items", []):
        text = v["snippet"]["title"].lower()
        views = int(v["statistics"].get("viewCount", 0))
        weight = 1 + min(views // 100000, 10)
        for cat, words in KEYWORDS.items():
            if any(w in text for w in words):
                scores[cat] += weight
    hot = sorted(scores, key=scores.get, reverse=True)
    log("Скаут: трендовые категории: "
        + ", ".join(f"{c}={scores[c]}" for c in hot[:3]))

    def rank(topic):
        try:
            return hot.index(topic["category"])
        except ValueError:
            return len(hot)

    unused_sorted = sorted(unused, key=rank)
    used = [t for t in data["topics"] if t.get("used")]
    data["topics"] = used + unused_sorted
    top = unused_sorted[0]
    log(f"Скаут: следующей идёт [{top['category']}] {top['subject'][:60]}")
    return data
