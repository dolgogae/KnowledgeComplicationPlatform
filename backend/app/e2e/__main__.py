from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from app.e2e.scenario import run_scenario


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the deterministic Group Brain MVP demo")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    arguments = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="group-brain-e2e-") as directory:
        report = run_scenario(Path(directory))
    payload = report.as_dict()
    if arguments.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        return
    print("Group Brain MVP deterministic demo: PASS")
    print(f"Group: {payload['groupName']}")
    print(f"Versions: {payload['versionCount']}")
    print(f"Conflict: {' vs '.join(payload['conflictObjects'])}")
    print(f"Final sources: {', '.join(payload['finalVaultAliases'])}")
    print(f"Policy epoch: {payload['finalPolicyEpoch']}")


if __name__ == "__main__":
    main()
