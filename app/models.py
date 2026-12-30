"""The video models on offer, and the checks on what people send them."""

import re
from collections.abc import Callable
from dataclasses import dataclass

from .errors import AppError

ASPECTS = ("16:9", "9:16", "1:1")
MAX_PROMPT = 2000
MAX_SEED = 2**31 - 1

FREE_DAILY_QUOTA = 300
"""Daily ZeroGPU seconds of a free Hugging Face account."""

XLARGE = 2
"""Every Space below runs on "xlarge" GPUs, which use quota twice as fast."""


@dataclass(frozen=True)
class Params:
    model_id: str
    prompt: str
    aspect: str
    duration: int
    seed: int
    steps: int = 0
    negative_prompt: str = ""


@dataclass(frozen=True)
class Range:
    min: int
    max: int
    default: int


@dataclass(frozen=True)
class VideoModel:
    id: str
    name: str
    summary: str
    space: str
    """Hugging Face Space ID, "owner/name"."""
    endpoint: str
    """The Gradio api_name, without its leading slash."""
    input_count: int
    """How many inputs the endpoint takes. scripts/check_spaces.py verifies it."""
    duration: Range
    build_inputs: Callable[[Params], list]
    """The endpoint's positional inputs."""
    reserved_seconds: Callable[[str, int, int], int]
    """GPU seconds the Space reserves for (aspect, duration, steps)."""
    steps: Range | None = None
    negative_prompt: bool = False

    @property
    def url(self) -> str:
        """ "owner/My_Space.name" is served from https://owner-my-space-name.hf.space"""
        return f"https://{re.sub(r'[^a-z0-9]+', '-', self.space.lower())}.hf.space"

    def quota_cost(self, aspect: str, duration: int, steps: int = 0) -> int:
        """Seconds of daily quota that must be free for this to start."""
        return self.reserved_seconds(aspect, duration, steps) * XLARGE


H3_SIZES = {"16:9": (960, 544), "9:16": (544, 960), "1:1": (544, 544)}
LTX_SIZES = {"16:9": (832, 480), "9:16": (480, 832), "1:1": (640, 640)}


def h3_canvas(aspect: str) -> str:
    width, height = H3_SIZES[aspect]
    return f"{width}x{height} · {aspect} fast"


def h3_seconds(aspect: str, duration: int, steps: int) -> int:
    """Mirrors `get_duration` in the MiniMax H3 Spaces' app.py."""
    width, height = H3_SIZES[aspect]
    frames = duration * 24
    while frames % 17 != 5:
        frames += 1
    latent_frames = (frames - 5) // 17 * 5 + 2
    rows = latent_frames * (height // 32) * (width // 32)
    denoise = steps * (1.1745e-4 * rows + 3.8396e-9 * rows**2)
    decode = 15 + 15 * (height * width * frames) / (960 * 544 * 124)
    return max(60, int(denoise + decode) + 22)


def ltx_inputs(p: Params) -> list:
    width, height = LTX_SIZES[p.aspect]
    return [
        p.prompt,
        p.negative_prompt or "worst quality, inconsistent motion, blurry, jittery, distorted",
        "",  # image path
        "",  # video path
        height,
        width,
        "text-to-video",
        p.duration,
        9,  # frames taken from an input video; unused here
        p.seed,
        False,  # randomize seed: the app picks it, so results can be repeated
        1,  # guidance scale; the distilled model expects 1
        True,  # second, sharper pass
    ]


MODELS = {
    m.id: m
    for m in (
        VideoModel(
            id="h3-fast",
            name="MiniMax H3 Fast",
            summary="Four-step version with sound. Best use of a free quota.",
            space="hugging-apps/minimax-h3-flashgen-4step",
            endpoint="generate",
            input_count=7,
            duration=Range(2, 14, 5),
            build_inputs=lambda p: [p.prompt, None, None, h3_canvas(p.aspect), p.duration, p.seed, False],
            reserved_seconds=lambda aspect, duration, _: h3_seconds(aspect, duration, 4),
        ),
        VideoModel(
            id="h3-quality",
            name="MiniMax H3 Quality",
            summary="Full model with sound. More detail, much more quota.",
            space="multimodalart/minimax-h3",
            endpoint="generate",
            input_count=8,
            duration=Range(2, 14, 4),
            steps=Range(10, 40, 20),
            build_inputs=lambda p: [
                p.prompt, None, None, h3_canvas(p.aspect), p.duration, p.steps, p.seed, False,
            ],
            reserved_seconds=h3_seconds,
        ),
        VideoModel(
            id="ltx",
            name="LTX-Video",
            summary="Quick and silent. Lets you say what to avoid.",
            space="Lightricks/ltx-video-distilled",
            endpoint="text_to_video",
            input_count=13,
            duration=Range(1, 8, 4),
            negative_prompt=True,
            build_inputs=ltx_inputs,
            reserved_seconds=lambda _aspect, duration, _steps: 75 if duration > 7 else 60,
        ),
    )
}  # fmt: skip


def _text(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise AppError("invalid", f"{name} must be text.")
    value = value.strip()
    if len(value) > MAX_PROMPT:
        raise AppError("invalid", f"{name} is too long. Keep it under {MAX_PROMPT} characters.")
    return value


def _whole(value: object, name: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:  # type(), since True is an int
        raise AppError("invalid", f"{name} must be a whole number from {low} to {high}.")
    return value


def parse_params(data: object) -> Params:
    """Checks untrusted input and returns clean params for a known model."""
    if not isinstance(data, dict):
        raise AppError("invalid", "The request is empty.")
    model_id = data.get("modelId")
    model = MODELS.get(model_id) if isinstance(model_id, str) else None
    if not model:
        raise AppError("invalid", "That model isn't available.")
    if data.get("aspect") not in ASPECTS:
        raise AppError("invalid", "Pick one of the listed shapes.")
    prompt = _text(data.get("prompt"), "The prompt")
    if not prompt:
        raise AppError("invalid", "Describe the video you want first.")
    return Params(
        model_id=model.id,
        prompt=prompt,
        aspect=data["aspect"],
        duration=_whole(data.get("duration"), "Length", model.duration.min, model.duration.max),
        seed=_whole(data.get("seed"), "Seed", 0, MAX_SEED),
        steps=_whole(data.get("steps"), "Steps", model.steps.min, model.steps.max) if model.steps else 0,
        negative_prompt=_text(data.get("negativePrompt", ""), "The avoid list")
        if model.negative_prompt
        else "",
    )
