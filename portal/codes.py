import json
import sys
from pathlib import Path

import pyotp

password, seed, recovery = json.loads(
    (Path(sys.argv[1]) / "accounts.json").read_text()
)[sys.argv[2]]
print(
    "Temporary password",
    password,
    "Current MFA code",
    pyotp.TOTP(seed).now(),
    "One-time recovery",
    recovery,
)
