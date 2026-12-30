"""Confirms every Space is up and still takes the inputs we send. Uses no GPU quota."""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.main import new_client  # noqa: E402
from app.models import MODELS  # noqa: E402
from app.spaces import find_endpoint  # noqa: E402


async def main() -> int:
    async with new_client() as http:
        found = await asyncio.gather(
            *(find_endpoint(http, m) for m in MODELS.values()), return_exceptions=True
        )
    for model, result in zip(MODELS.values(), found, strict=True):
        failed = isinstance(result, Exception)
        print(f"FAIL {model.name}: {result}" if failed else f"ok   {model.name}")
    return int(any(isinstance(r, Exception) for r in found))


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
