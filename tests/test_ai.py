from datetime import datetime, timedelta, timezone

import pytest
from sklearn.model_selection import StratifiedKFold, cross_val_score

from app.ai.analyzer import analyze, build_classifier, infer_tags, parse_window, text_similarity, training_rows

NOON = datetime(2026, 5, 4, 12, 0, tzinfo=timezone(timedelta(hours=5)))


def test_demo_sentence():
    result = analyze("20 fresh vegetable meals available before 7 PM", NOON)
    assert (result.category, result.quantity, result.unit) == ("prepared_meals", 20, "meals")
    assert result.diets == ["vegetarian"]  # vegan is not assumed
    assert result.window_start == NOON
    assert result.window_end == NOON.replace(hour=19)


@pytest.mark.parametrize("text,quantity,unit", [
    ("10 kg fresh apples", 10, "kg"), ("5kg rice", 5, "kg"), ("12 litres of milk by 6 pm", 12, "litres"),
    ("40 burger buns", 40, "items"), ("Bread before 7 PM", None, "items"),
    ("from 5 to 7 pm, 30 lunch boxes", 30, "meals"), ("chicken curry, 15 portions", 15, "meals")])
def test_quantity(text, quantity, unit):
    result = analyze(text, NOON)
    assert (result.quantity, result.unit) == (quantity, unit)


def test_time_that_has_passed_means_tomorrow():
    start, end, found = parse_window("before 7 PM", NOON.replace(hour=21))
    assert found and end == NOON.replace(hour=19) + timedelta(days=1)
    assert start < end


@pytest.mark.parametrize("text,start,end", [
    ("between 5 and 7 PM", 17, 19), ("from 1 pm to 3 pm", 13, 15), ("until 19:00", 12, 19)])
def test_windows(text, start, end):
    assert parse_window(text, NOON)[:2] == (NOON.replace(hour=start), NOON.replace(hour=end))


def test_impossible_time_uses_the_default():
    assert parse_window("before 27 pm", NOON)[2] is False


@pytest.mark.parametrize("text,diets,allergens", [
    ("vegetable curry with chicken", [], []), ("vegan lentil stew", ["vegan", "vegetarian"], []),
    ("nut-free vegetable rice", ["vegetarian"], []), ("vegetable rice with no meat", ["vegetarian"], []),
    ("almond cake", [], ["egg", "gluten", "nuts"]), ("vegan paneer", ["vegetarian"], ["dairy"]),
    ("gluten-free lentils", ["gluten_free", "vegetarian"], []), ("halal beef curry", ["halal"], []),
    ("not vegetarian rice", [], []), ("non-halal beef", [], [])])
def test_tags(text, diets, allergens):
    result = infer_tags(text)
    assert (result["diets"], result["allergens"]) == (diets, allergens)


def test_similarity_prefers_related_text():
    related, unrelated = text_similarity("fresh vegetable meals", ["vegetable meals for dinner", "milk and juice"])
    assert related > unrelated


def test_classifier_accuracy():
    texts, labels = training_rows()
    folds = StratifiedKFold(5, shuffle=True, random_state=7)
    accuracy = cross_val_score(build_classifier(), texts, labels, cv=folds).mean()
    print(f"\n5-fold accuracy: {accuracy:.1%} on {len(texts)} examples")
    assert accuracy > 0.6
