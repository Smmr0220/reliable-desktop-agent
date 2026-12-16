"""Run the packaged CLI from a source checkout, even with a different installed version."""
from pathlib import Path
import sys


def main():
    source = Path(__file__).resolve().parent / "src"
    sys.path.insert(0, str(source))
    from desktop_agent import cli_app

    if not Path(cli_app.__file__).resolve().is_relative_to(source):
        raise RuntimeError(f"Unexpected desktop agent source: {cli_app.__file__}")
    return cli_app.main()


if __name__ == "__main__":
    raise SystemExit(main())
