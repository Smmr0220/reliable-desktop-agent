"""Choose one implementation for a trial. Only the comparator needs an upstream checkout."""

from hashlib import sha256
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace

LAB = Path(__file__).resolve().parents[1]
SOURCE = LAB / "src"
BASELINE = LAB / ".baseline"
REVISION = "4fb4bd9e67a1de575e5071b5a63afd19a115c2b0"
BASELINE_SHA256 = "406e61df13b72e2498bafd4faf8cb71cbb85720c84addebee817f3e238145616"
PACKAGE = BASELINE / "gui_agents"
COMPONENT = PACKAGE / "s3"
RUNTIME = runpy.run_path(str(SOURCE / "desktop_agent/runtime.py"))


def require_baseline():
    """Validate the pinned comparator's Python sources, accepting LF and CRLF checkouts."""
    digest = sha256()
    for p in sorted(COMPONENT.rglob("*.py"), key=lambda p: p.relative_to(COMPONENT).as_posix()):
        digest.update(p.relative_to(COMPONENT).as_posix().encode() + b"\0")
        digest.update(p.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    package = PACKAGE / "__init__.py"
    if digest.hexdigest() != BASELINE_SHA256 or not package.is_file() or package.read_bytes():
        raise RuntimeError(f"Expected unmodified baseline {REVISION} under .baseline. See docs/EVALUATION.md.")
    return BASELINE


def baseline_files():
    """Archive only the code used by the comparator and its license."""
    require_baseline()
    return [BASELINE / "LICENSE", PACKAGE / "__init__.py", *sorted(COMPONENT.rglob("*.py"))]


def load_components(checkout):
    """Bind the same instrumentation to the implementation selected for this process."""
    if checkout == BASELINE:
        sys.path.insert(0, str(require_baseline()))
        from gui_agents.s3.agents import worker
        from gui_agents.s3.agents.agent_s import AgentS3 as Agent
        from gui_agents.s3.agents.code_agent import CodeAgent
        from gui_agents.s3.agents.grounding import OSWorldACI
        from gui_agents.s3.core.mllm import LMMAgent
        from gui_agents.s3.utils import common_utils, formatters
    elif checkout == SOURCE:
        sys.path.insert(0, str(SOURCE))
        from desktop_agent.agents import worker
        from desktop_agent.agents.agent import DesktopAgent as Agent
        from desktop_agent.agents.code_agent import CodeAgent
        from desktop_agent.agents.grounding import OSWorldACI
        from desktop_agent.core.mllm import LMMAgent
        from desktop_agent.utils import common_utils, formatters
    else:
        raise ValueError(f"Unknown checkout {checkout}")
    if not Path(worker.__file__).resolve().is_relative_to(checkout):
        raise RuntimeError(f"Unexpected worker imported from {worker.__file__}")
    return SimpleNamespace(worker=worker, agent=Agent, code_agent=CodeAgent, grounding=OSWorldACI,
                           model=LMMAgent, common_utils=common_utils, formatters=formatters)


def source_files():
    files = [LAB / n for n in ("pyproject.toml", "uv.lock", "LICENSE", "NOTICE", "run_agent.py")]
    for folder in ("src/desktop_agent", "evaluation"):
        files.extend(p for p in (LAB / folder).rglob("*") if p.suffix in (".py", ".sh"))
    return {p.relative_to(LAB).as_posix(): sha256(p.read_bytes()).hexdigest() for p in sorted(files)}
