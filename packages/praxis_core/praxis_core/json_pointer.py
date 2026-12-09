from copy import deepcopy
from typing import Any


class JsonPointerError(ValueError):
    pass


def resolve_json_pointer(document: Any, pointer: str) -> Any:
    if pointer == "":
        return deepcopy(document)
    if not pointer.startswith("/"):
        raise JsonPointerError("JSON Pointer must start with '/' or be empty")
    current = document
    for raw_token in pointer[1:].split("/"):
        token = raw_token.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict) and token in current:
            current = current[token]
        elif isinstance(current, list) and token.isdigit() and int(token) < len(current):
            current = current[int(token)]
        else:
            raise JsonPointerError(f"JSON Pointer {pointer!r} did not resolve")
    return deepcopy(current)
