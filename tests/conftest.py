import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import load_settings  # noqa: E402


@pytest.fixture
def settings(tmp_path):
    """Real settings, but history/output written to a temp dir."""
    s = load_settings(ROOT / "config" / "settings.yaml")
    s.raw["history"] = {
        "processed_articles_file": str(tmp_path / "processed.json"),
        "story_tracker_file": str(tmp_path / "tracker.json"),
        "run_history_file": str(tmp_path / "runs.json"),
        "tracker_retention_days": 30,
        "max_tracked_stories": 60,
        "max_run_history": 200,
    }
    s.raw["newsletter"]["output_dir"] = str(tmp_path / "out")
    return s
