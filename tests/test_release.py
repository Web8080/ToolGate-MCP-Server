# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Release checks: README diagrams, honest limitations, logo,
# screenshots and data model drift fail CI if they go missing or stale.
# Connections: reads README.md, docs/ and the registry schema only.

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_readme_system_design_diagrams_present():
    assert "## System design" in README
    assert "### High-Level Design" in README
    assert "### Low-Level Design" in README
    assert "flowchart" in README
    assert "classDiagram" in README
    assert "erDiagram" in (ROOT / "docs" / "data-model.md").read_text(encoding="utf-8")


def test_readme_honest_limitations_and_labels_present():
    assert re.search(r"^## Honest limitations$", README, re.MULTILINE)
    for label in ("Implemented", "Customer deployment design", "Roadmap"):
        assert label in README
    section = README.split("## Honest limitations", 1)[1]
    for topic in ("simulated", "not been tested", "trust",
                  "failure", "scale", "Customer deployment design"):
        assert topic.lower() in section.lower(), topic


def test_readme_logo_screenshot_and_dbdiagram_link():
    assert "docs/logo.svg" in README
    assert "docs/dashboard.png" in README
    assert "docs/dashboard-mobile.png" in README
    assert "https://dbdiagram.io/" in README
    for name in ("logo.svg", "dashboard.png", "dashboard-mobile.png",
                 "data-model.md", "schema.dbml"):
        path = ROOT / "docs" / name
        assert path.is_file() and path.stat().st_size > 0, name
    assert (ROOT / "docs" / "dashboard.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert (ROOT / "docs" / "dashboard-mobile.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_readme_style_rules():
    assert "\u2014" not in README
    assert "Author: Victor Ibhafidon" in README
    assert "MIT" in README


def test_data_model_matches_real_schema():
    spec = importlib.util.spec_from_file_location(
        "gen_schema", ROOT / "scripts" / "gen_schema.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["gen_schema"] = module
    spec.loader.exec_module(module)
    model = module.tables()
    assert (ROOT / "docs" / "schema.dbml").read_text(encoding="utf-8") == module.dbml(model)
    data_model = (ROOT / "docs" / "data-model.md").read_text(encoding="utf-8")
    assert module.er_diagram(model) in data_model
