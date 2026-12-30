"""Only for a fresh, isolated lab on Python 3.12. Synthetic credentials."""

import telnetlib
import sys


def run(lines):
    with telnetlib.Telnet("127.0.0.1", 8990, 5) as t:
        for prompt, value in [
            (b"Authentication required.", b"jcliadmin"),
            (b"Password:", b"jclipwd"),
        ]:
            if prompt not in t.read_until(prompt, 4):
                raise RuntimeError("Lab login failed")
            t.write(value + b"\r\n")

        def read():
            i, _, v = t.expect([b"jcli : ", b"> "], 5)
            if i < 0:
                raise RuntimeError(v[-100:])
            return v.decode(errors="ignore")

        read()
        for line in lines:
            t.write(line.encode() + b"\r\n")
            print(read().strip())


if __name__ == "__main__":
    run(
        sys.argv[1:]
        or """group -a
gid test
ok
user -a
gid test
uid lab
username lab
password test123
ok
smppccm -a
cid trial
host 127.0.0.1
port 2776
username demo
password carrier
res_to 0.3
requeue_delay 1
con_loss_delay 0.1
con_fail_delay 0.1
submit_throughput 100
logprivacy yes
ok
mtrouter -a
type DefaultRoute
connector smppc(trial)
rate 0
ok
smppccm -1 trial
smppccm -l""".splitlines()
    )
