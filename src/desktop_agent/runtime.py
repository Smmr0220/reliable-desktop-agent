"""Run settings shared by the Windows CLI and the controlled desktop runner."""
from hashlib import sha256
import os
from pathlib import Path
from urllib.parse import urlsplit

HISTORY = 2
WORKER_STEPS = 15
CODE_STEPS = 20
MODEL_CAP = 80
SCREEN_LIMIT = 2400
THINKING = False


def _endpoint(prefix, default):
    url = os.getenv(prefix + "_ENDPOINT_URL") or default
    key = os.getenv(prefix + "_API_KEY")
    if not key and urlsplit(url).hostname in {"localhost", "127.0.0.1", "::1"}:
        key = "local"
    return {"base_url": url, "api_key": key}


def main_engine_params():
    return dict(engine_type="qwen", model="qwen38-flash-next", temperature=0,
                enable_thinking=THINKING, **_endpoint("QWEN", "http://127.0.0.1:18000/v1"))


def ground_engine_params():
    return dict(engine_type="openai", model="ui-tars-1.5-7b", grounding_width=2408, grounding_height=1344,
                **_endpoint("UI_TARS", "http://127.0.0.1:18001/v1"))

def source_digest():
    """Content identifier also valid after a patch has been applied to a clean checkout."""
    root = Path(__file__).resolve().parent
    digest = sha256()
    for path in sorted(root.rglob("*.py")):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()
