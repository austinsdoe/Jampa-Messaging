"""Review saved aggregate results without starting a service."""

from pathlib import Path
import json

for path in sorted(Path(__file__).with_name("evidence").glob("*.json")):
    data = json.loads(path.read_text())
    if "checks" not in data:
        continue
    checks = data["checks"]
    failed = [x["case"] for x in checks if not x["passed"]]
    print(
        f"{path.stem:15} {len(checks) - len(failed):2}/{len(checks):2}  "
        + ", ".join(failed)
    )
