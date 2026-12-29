"""Legacy offline builder; deliberately refuses to stamp old data as freshly fetched."""
from pathlib import Path
import runpy
import sys

if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--verify-existing"]):
        raise SystemExit("Use RP/update-laws.cmd for a complete validated refresh.")
    sys.argv[1:] = ["--verify-existing"]
    runpy.run_path(str(Path(__file__).with_name("lawbase_pipeline.py")), run_name="__main__")
