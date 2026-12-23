"""Turns a free-text food description into structured fields.

Three small parts, all offline:
1. a TF-IDF + logistic regression classifier picks the food category;
2. a keyword knowledge base suggests diets and allergens, and says why;
3. patterns read the quantity and the pickup window.
Suggestions are always shown to the donor for confirmation.
"""
import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from functools import lru_cache

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics.pairwise import cosine_similarity
from sklearn.pipeline import Pipeline, make_pipeline, make_union

from .training_data import EXAMPLES


def build_classifier() -> Pipeline:
    features = make_union(
        TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True),
        TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True))
    return make_pipeline(features, LogisticRegression(alpha=0.05, max_iter=2000))


def training_rows() -> tuple[list[str], list[str]]:
    rows = [(text, label) for label, texts in EXAMPLES.items() for text in texts]
    return [r[0] for r in rows], [r[1] for r in rows]


@lru_cache(maxsize=1)
def classifier() -> Pipeline:
    return build_classifier().fit(*training_rows())


# --- diets and allergens ----------------------------------------------------
MEAT = "chicken beef mutton lamb meat fish tuna prawn prawns shrimp seafood kebab kebabs keema qeema haleem nihari turkey duck sausage sausages pepperoni".split()
NOT_HALAL = "pork bacon ham wine beer alcohol".split()
ANIMAL = "milk cheese butter cream yogurt yoghurt dahi paneer egg eggs honey ghee custard kheer mayonnaise".split()
VEGETARIAN = "vegetable vegetables veggie vegetarian vegan daal dal lentil lentils chickpea chickpeas beans fruit fruits salad paneer".split()
ALLERGEN_WORDS = {
    "nuts": "nut nuts peanut peanuts almond almonds cashew cashews walnut walnuts pistachio pistachios".split(),
    "dairy": "milk cheese butter cream yogurt yoghurt dahi paneer ghee custard kheer pizza".split(),
    "gluten": "bread loaf loaves bun buns roll rolls naan roti pasta noodles pizza cake cakes cookie cookies wheat flour croissant croissants sandwich sandwiches biscuit biscuits".split(),
    "egg": "egg eggs omelette mayonnaise cake cakes".split(),
    "soy": "soy soya tofu".split(),
    "seafood": "fish tuna prawn prawns shrimp seafood".split(),
}
FREE_OF = {"nuts": r"nuts?", "dairy": r"dairy|milk|lactose", "gluten": r"gluten|wheat",
           "egg": r"eggs?", "soy": r"soya?", "seafood": r"seafood|fish"}


def _remove_negated(text: str) -> tuple[str, set[str]]:
    """Take out phrases such as "nut-free" or "no meat" and report free-of allergens."""
    free: set[str] = set()
    for allergen, names in FREE_OF.items():
        pattern = rf"\b(?:{names})[\s-]*free\b|\b(?:no|without)\s+(?:{names})\b"
        if re.search(pattern, text):
            free.add(allergen)
            text = re.sub(pattern, " ", text)
    text = re.sub(r"\b(?:no|without|not|non)[\s-]+\w+|\b\w+[\s-]free\b", " ", text)
    return text, free


def infer_tags(description: str) -> dict:
    text, free = _remove_negated(description.lower())
    words = set(re.findall(r"[a-z]+", text))
    reasons: list[str] = []
    meat = sorted(words & set(MEAT + NOT_HALAL))
    animal = sorted(words & set(ANIMAL))
    diets: set[str] = set()
    says_plant = "vegetarian" in words or "vegan" in words
    if meat:
        reasons.append(f"Contains {', '.join(meat)}, so not vegetarian")
    elif plant := sorted(words & set(VEGETARIAN)):
        diets.add("vegetarian")
        reasons.append(f"Vegetarian because of: {', '.join(plant)}")
    if "vegan" in words and not meat and not animal:
        diets.add("vegan")
        reasons.append("Description says vegan")
    if "halal" in words and not words & set(NOT_HALAL):
        diets.add("halal")
        reasons.append("Description says halal")
    if "gluten" in free:
        diets.add("gluten_free")
        reasons.append("Description says gluten-free")
    allergens = sorted(a for a, names in ALLERGEN_WORDS.items() if words & set(names) and a not in free)
    if allergens:
        reasons.append(f"Possible allergens: {', '.join(allergens)}")
    if meat and says_plant:
        reasons.append("The text mentions both meat and vegetarian food, please check")
    return {"diets": sorted(diets), "allergens": allergens, "reasons": reasons}


# --- quantity and time ------------------------------------------------------
UNITS = {"meals": r"meals?|servings?|portions?|plates?|dinners?|lunch(?:es)?|thalis?",
         "kg": r"kgs?|kilos?|kilograms?", "litres": r"lit(?:re|er)s?|l"}
CLOCK = r"(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)?"


def _to_time(hour: str, minute: str | None, half: str | None, fallback: str | None = None) -> time | None:
    h, m, half = int(hour), int(minute or 0), (half or fallback or "").replace(".", "")
    if half:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if half == "pm" else 0)
    return time(h, m) if h < 24 and m < 60 else None


def parse_window(text: str, now: datetime) -> tuple[datetime, datetime, bool]:
    """Return start, end and whether a time was found. Default is the next 4 hours."""
    lower = text.lower()
    day = now.date() + timedelta(days=1 if re.search(r"\btomorrow\b", lower) else 0)
    start = end = None
    if m := re.search(rf"\b(?:between|from)\s+{CLOCK}\s*(?:and|to|until|till|-)\s*{CLOCK}", lower):
        start = _to_time(m[1], m[2], m[3], m[6])
        end = _to_time(m[4], m[5], m[6])
    elif m := re.search(rf"\b(?:before|by|until|till)\s+{CLOCK}", lower):
        end = _to_time(m[1], m[2], m[3])
    if end is None:
        begin = now if day == now.date() else datetime.combine(day, time(9), now.tzinfo)
        return begin, begin + timedelta(hours=4), False
    finish = datetime.combine(day, end, now.tzinfo)
    begin = datetime.combine(day, start, now.tzinfo) if start else None
    if begin and finish <= begin:
        finish += timedelta(days=1)
    if finish <= now:  # "before 7 PM" typed at 9 PM means tomorrow
        finish += timedelta(days=1)
        begin = begin + timedelta(days=1) if begin else None
    if begin is None:
        begin = now if day == now.date() else datetime.combine(day, time(0), now.tzinfo)
    return max(begin, now), finish, True


def parse_quantity(text: str) -> tuple[int | None, str]:
    lower = text.lower()
    lower = re.sub(r"\b(?:between|from)\s+" + CLOCK + r"\s*(?:and|to|until|till|-)\s*" + CLOCK, " ", lower)
    lower = re.sub(r"\b(?:before|by|until|till|at|after)\s+" + CLOCK, " ", lower)
    for unit, names in UNITS.items():
        if m := re.search(rf"\b(\d+)\s*(?:{names})\b", lower):
            return int(m[1]), unit
    number = re.search(r"\b(\d+)\b", lower)
    # "20 fresh vegetable meals": the unit follows a few words later
    unit = next((u for u in ("meals", "kg", "litres")
                 if number and re.match(rf"\s*(?:[a-z-]+\s+){{1,4}}(?:{UNITS[u]})\b", lower[number.end():])), "items")
    return (int(number[1]) if number else None), unit


@dataclass(frozen=True)
class Analysis:
    title: str
    category: str
    confidence: float
    alternatives: list[dict]
    diets: list[str]
    allergens: list[str]
    reasons: list[str]
    quantity: int | None
    unit: str
    window_start: datetime
    window_end: datetime
    window_found: bool


def clean_text(text: str) -> str:
    """Drop times and numbers, which say nothing about the kind of food."""
    text = re.sub(rf"\b(?:available\s+)?(?:between|from)\s+{CLOCK}\s*(?:and|to|until|till|-)\s*{CLOCK}", " ", text, flags=re.I)
    text = re.sub(rf"\b(?:available\s+)?(?:before|by|until|till)\s+{CLOCK}", " ", text, flags=re.I)
    text = re.sub(r"\b(?:today|tonight|tomorrow|available)\b", " ", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip(" .,")


def analyze(description: str, now: datetime | None = None) -> Analysis:
    now = now or datetime.now().astimezone()
    food = clean_text(description) or description
    model = classifier()
    ranked = sorted(zip(model.predict_proba([food])[0], model.classes_), reverse=True)
    tags = infer_tags(description)
    quantity, unit = parse_quantity(description)
    start, end, found = parse_window(description, now)
    title = re.sub(r"^\d+\s*(?:kgs?|kilos?|lit(?:re|er)s?)?\s*(?:of\s+)?", "", food, flags=re.I) or food
    return Analysis(
        title=(title[0].upper() + title[1:])[:80], category=str(ranked[0][1]),
        confidence=round(float(ranked[0][0]), 3),
        alternatives=[{"category": str(c), "confidence": round(float(p), 3)} for p, c in ranked[1:3]],
        quantity=quantity, unit=unit, window_start=start, window_end=end, window_found=found, **tags)


def text_similarity(description: str, others: list[str]) -> list[float]:
    """Cosine similarity (0 to 1) between a donation and each request text."""
    if not others:
        return []
    vectors = classifier()[0].transform([clean_text(description), *others])
    return [min(1.0, max(0.0, float(s))) for s in cosine_similarity(vectors[0], vectors[1:])[0]]
