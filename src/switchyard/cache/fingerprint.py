import hashlib
import json
from typing import Any

from switchyard.routing.router import Route

NO_EFFECT_ON_ANSWER = {"model", "stream", "stream_options", "user"}
SET_BY_GATEWAY = {"max_tokens", "max_completion_tokens"}


def fingerprint(route: Route, body: dict[str, Any], max_tokens: int) -> str:
    primary = route.candidates[0]
    document = {
        "alias": route.alias,
        "target": primary.label,
        "params": primary.target.params,
        "max_tokens": max_tokens,
        "request": {
            name: value
            for name, value in body.items()
            if name not in NO_EFFECT_ON_ANSWER and name not in SET_BY_GATEWAY
        },
    }
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()
