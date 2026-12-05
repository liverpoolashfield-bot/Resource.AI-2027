"""Write the OpenAPI document to core/openapi.json: `python -m resourceai.export_openapi`."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .api.app import create_app
from .graph.store import InMemoryGraphStore
from .platform import Platform
from .security.zerotrust import TokenVerifier

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "openapi.json"


def build_schema() -> dict:
    # The verifier key is never used: only the schema is generated.
    app = create_app(Platform.create(InMemoryGraphStore()),
                     TokenVerifier("export-only", "resourceai", "resourceai-core"))
    return app.openapi()


def render() -> str:
    return json.dumps(build_schema(), indent=2, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    path = Path(argv[0]) if argv else DEFAULT_PATH
    path.write_text(render(), encoding="utf-8")
    print(f"wrote {path}")


if __name__ == "__main__":
    main()
