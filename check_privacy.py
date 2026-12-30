import pathlib
import os
from suite import check

logs = pathlib.Path(os.environ["ROOT_PATH"]) / "var/log/jasmin"
for tag in ["JAMPA_LAB_MARKER", "9999400000", "9999400099", "9999400999"]:
    hits = [p.name for p in logs.glob("*.log") if tag in p.read_text(errors="replace")]
    check("log scan " + tag, not hits, hits)
