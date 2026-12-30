import pytest

from app.errors import AppError, from_space
from app.models import ASPECTS, FREE_DAILY_QUOTA, MODELS, parse_params

BASE = {"modelId": "h3-fast", "prompt": " a fox ", "aspect": "16:9", "duration": 5, "steps": 20, "seed": 7}


@pytest.mark.parametrize("aspect", ASPECTS)
@pytest.mark.parametrize("model", MODELS.values(), ids=lambda m: m.id)
def test_inputs_and_default_cost(model, aspect):
    params = parse_params({**BASE, "modelId": model.id, "aspect": aspect})
    assert len(model.build_inputs(params)) == model.input_count
    steps = model.steps.default if model.steps else 0
    assert model.quota_cost(aspect, model.duration.default, steps) <= FREE_DAILY_QUOTA


def test_input_positions():
    def inputs(model_id):
        return MODELS[model_id].build_inputs(parse_params({**BASE, "modelId": model_id}))

    assert inputs("h3-fast") == ["a fox", None, None, "960x544 · 16:9 fast", 5, 7, False]
    assert inputs("h3-quality") == ["a fox", None, None, "960x544 · 16:9 fast", 5, 20, 7, False]
    assert inputs("ltx")[4:11] == [480, 832, "text-to-video", 5, 9, 7, False]


def test_quota_matches_the_spaces_own_estimate():
    assert MODELS["h3-quality"].quota_cost("16:9", 5, 28) == 304
    assert MODELS["h3-fast"].quota_cost("16:9", 5) == 132


def test_space_url():
    assert MODELS["ltx"].url == "https://lightricks-ltx-video-distilled.hf.space"


def test_drops_settings_the_model_lacks():
    params = parse_params({**BASE, "negativePrompt": "x", "extra": 1})
    assert (params.prompt, params.steps, params.negative_prompt) == ("a fox", 0, "")


@pytest.mark.parametrize(
    "change",
    [
        {"modelId": "nope"},
        {"modelId": ["h3-fast"]},
        {"prompt": "  "},
        {"prompt": None},
        {"prompt": "x" * 2001},
        {"aspect": "2:1"},
        {"aspect": []},
        {"duration": 99},
        {"duration": "5"},
        {"duration": 5.5},
        {"duration": True},
        {"modelId": "h3-quality", "steps": 500},
        {"seed": -1},
        {"seed": None},
        {"modelId": "ltx", "negativePrompt": 3},
    ],
)
def test_rejects_bad_input(change):
    with pytest.raises(AppError) as e:
        parse_params({**BASE, **change})
    assert e.value.code == "invalid"


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("You have exceeded your GPU quota (66s requested vs. 12s left). Try again in 3:04:05", "quota"),
        ("ZeroGPU quota exceeded: You have exceeded your ZeroGPU runs limit. Use a token", "quota"),
        ("This prompt was flagged by a content filter and wasn't run.", "filtered"),
        ("GPU task aborted", "offline"),
        ("Invalid token", "token"),
        ("Boom", "failed"),
        (None, "failed"),
    ],
)
def test_error_codes(raw, code):
    assert from_space(raw).code == code


def test_error_text():
    assert "3:04:05" in from_space("<b>GPU quota</b> exceeded. Try again in 3:04:05").message
    assert from_space("<a href='x'>Boom</a>").message == "The model stopped: Boom"
