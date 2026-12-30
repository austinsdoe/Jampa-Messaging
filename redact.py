"""Lab log filter. Use only as a second line after disabling payload logging."""

import logging
import re


class Mask(logging.Filter):
    def filter(self, record):
        # No debug PDU or credentials are needed in this lab.
        if record.levelno < logging.INFO:
            return False
        msg = record.getMessage()
        msg = re.sub(
            r"(?i)\[(?:from|to|content|password|source_addr|destination_addr):[^\]]*\]",
            "[private]",
            msg,
        )
        msg = re.sub(r"(?<!\d)\+?\d{7,15}(?!\d)", "[number]", msg)
        record.msg = msg
        record.args = ()
        return True


def install():
    original = logging.Handler.handle

    def handle(handler, record):
        if Mask().filter(record):
            return original(handler, record)
        return False

    logging.Handler.handle = handle
