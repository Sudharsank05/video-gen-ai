"""Errors worded for the person using the app."""

import re

STATUS = {
    "invalid": 400,
    "access": 401,
    "token": 401,
    "filtered": 422,
    "quota": 429,
    "failed": 502,
    "network": 502,
    "offline": 503,
}

BAD_TOKEN = "Hugging Face didn't accept the token. Check it and try again."


class AppError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message

    @property
    def status(self) -> int:
        return STATUS[self.code]


def from_space(raw: object) -> AppError:
    """Turns whatever a Space reports into something a person can act on."""
    text = re.sub(r"<[^>]*>", " ", raw) if isinstance(raw, str) else ""
    text = " ".join(text.split())

    def says(pattern: str) -> bool:
        return re.search(pattern, text, re.I) is not None

    if says(r"quota"):
        wait = re.search(r"try again in ([\d:]+(?: days?, [\d:]+)?)", text, re.I)
        when = f" It frees up in {wait[1]}." if wait else ""
        return AppError(
            "quota", f"Not enough free GPU time left today for this video.{when} A shorter clip needs less."
        )
    if says(r"(invalid|expired).*token|token.*(invalid|expired)|unauthori[sz]ed|log ?in"):
        return AppError("token", BAD_TOKEN)
    if says(r"flagged|safety|content filter|nsfw"):
        return AppError(
            "filtered", "The model's content filter blocked this prompt. Reword it and try again."
        )
    if says(r"still loading|no gpu|gpu task aborted|queue is full|too many"):
        return AppError(
            "offline",
            "The model is busy or still starting. Try again in a minute, or pick another model.",
        )
    if text:
        return AppError("failed", f"The model stopped: {text[:240]}")
    return AppError(
        "failed", "The model stopped without giving a reason. Try again, or pick another model."
    )


def from_status(status: int) -> AppError:
    if status in (401, 403):
        return AppError("token", BAD_TOKEN)
    if status == 429:
        return AppError("offline", "The model is getting too many requests. Try again in a minute.")
    return AppError("offline", "This model is offline right now. Pick another one, or try again later.")
