"""Reuse the fake Plex Media Server of the Plex tests (T15 S3)."""
import sys
from pathlib import Path

directory = str(Path(__file__).resolve().parent.parent / "plex")
if directory not in sys.path:
    sys.path.insert(0, directory)
