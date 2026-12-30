from pathlib import Path
import os

base = Path(os.environ["ROOT_PATH"])
for d in ("db", "log", "var/log/jasmin", "etc/jasmin/store", "etc/jasmin/resource"):
    (base / d).mkdir(parents=True, exist_ok=True)
(base / "rabbitmq.conf").write_text("listeners.tcp.1 = 127.0.0.1:5672\n")
import shutil

# Use the spec from the pinned Jasmin source distribution.
src = Path(os.environ["JASMIN_SRC"]) / "misc/config"
shutil.copyfile(
    src / "resource/amqp0-9-1.xml", base / "etc/jasmin/resource/amqp0-9-1.xml"
)
import re

text = (src / "jasmin.cfg").read_text()
text = re.sub(r"^#bind\s*= 0.0.0.0", "bind = 127.0.0.1", text, flags=re.M)
text = re.sub(r"^#log_privacy.*", "log_privacy = True", text, flags=re.M)
text = text.replace(
    "#submit_retrial_delay_smppc_not_ready = 30",
    "submit_retrial_delay_smppc_not_ready = 1",
)
(base / "etc/jasmin/jasmin.cfg").write_text(text)
from cryptography.fernet import Fernet

with (base / "queue.key").open("xb") as f:
    f.write(Fernet.generate_key())
