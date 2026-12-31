"""Bounded contact import shared by quick sends and the campaign studio."""

import csv, io, re, zipfile
from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import openpyxl
import phonenumbers
from psycopg.types.json import Jsonb
from core.engine import Denied, first, need
from .store import normalize

FIELDS = ("county", "tag", "company", "birthday", "anniversary", "zone")


def zone(value):
    try:
        return ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise Denied("Unknown IANA time zone.") from None


def profile(row):
    data = {}
    for k in FIELDS:
        text = str(row.get(k) or "").strip()
        if not text:
            continue
        need(
            len(text) <= 80
            and text[0] not in "=+-@"
            and not re.search(r"[{}\x00-\x1f]", text),
            "Invalid " + k,
        )
        if k in ("birthday", "anniversary"):
            try:
                text = date.fromisoformat(text).isoformat()
            except ValueError:
                raise Denied("Expected YYYY-MM-DD for " + k) from None
        if k == "zone":
            zone(text)
        data[k] = text
    return data


def international(raw, region):
    if region == "LR" or raw.startswith("+"):
        return normalize(raw)
    need(region in phonenumbers.SUPPORTED_REGIONS, "Unknown region.")
    try:
        v = phonenumbers.parse(raw, region)
        if phonenumbers.is_possible_number(v):
            return phonenumbers.format_number(v, phonenumbers.PhoneNumberFormat.E164)
    except phonenumbers.NumberParseException:
        pass
    raise Denied("Invalid number.")


def parse(raw, filename):
    need(0 < len(raw) <= 5242880, "Use a file up to 5 MB.")
    try:
        if filename.lower().endswith(".xlsx"):
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                need(
                    len(z.infolist()) < 200
                    and sum(i.file_size for i in z.infolist()) <= 32 * 1024**2,
                    "Workbook exceeds expansion limit.",
                )
                need(
                    not any(
                        re.search(r"(vba|externalLinks|embeddings|\.bin$)", n, re.I)
                        for n in z.namelist()
                    )
                    and b"macroenabled" not in z.read("[Content_Types].xml").lower(),
                    "No macros or external data.",
                )
            wb = openpyxl.load_workbook(
                io.BytesIO(raw), read_only=True, data_only=False, keep_links=False
            )
            try:
                need(
                    len(wb.sheetnames) == 1 and len(wb.worksheets) == 1,
                    "Use a single worksheet.",
                )
                sheet = wb.worksheets[0]
                sheet.reset_dimensions()
                for values in sheet.iter_rows():
                    need(
                        len(values) <= 32
                        and all(cell.data_type not in ("f", "e") for cell in values),
                        "No formulas, errors or more than 32 columns.",
                    )
                    yield [
                        v.date().isoformat()
                        if isinstance(v, datetime)
                        else str(v)
                        if v is not None
                        else ""
                        for v in (cell.value for cell in values)
                    ]
            finally:
                wb.close()
        else:
            need(filename.lower().endswith(".csv"), "Use CSV or XLSX.")
            yield from csv.reader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
    except Denied:
        raise
    except Exception:
        raise Denied("Invalid CSV or Excel workbook.") from None


def preview(c, raw, filename, phone_col, name_col, actor, region="LR"):
    rows = parse(raw, filename)
    names = next(rows, [])
    need(
        2 <= len(names) <= 32
        and all(names)
        and len(set(names)) == len(names)
        and phone_col != name_col
        and {phone_col, name_col} <= set(names),
        "Check column mapping.",
    )
    known = {x["phone"] for x in c.execute("select phone from contacts")}
    stopped = {
        x["destination"]
        for x in c.execute(
            "select destination from permissions where suppressed union select phone from optouts where active"
        )
    }
    items = []
    seen = {}
    for i, values in enumerate(rows, 1):
        need(
            i <= 10000 and all("\x00" not in v and len(v) < 512 for v in values),
            "Maximum 10,000 rows. Check field lengths.",
        )
        row = dict(zip(names, values, strict=False))
        label = row.get(name_col, "").strip()
        phone = ""
        data = {}
        try:
            need(len(values) <= len(names), "Unexpected columns")
            phone = international(row.get(phone_col, "").strip(), region)
            need(phone not in stopped, "Suppressed")
            need(phone not in known, "Duplicate in directory")
            need(0 < len(label) <= 80 and label[0] not in "=+-@", "Invalid name")
            data = profile(row)
            if phone in seen:
                old = items[seen[phone]]
                if (label, data) != (old[2], old[4]):
                    old[3] = "Duplicate conflict. Correct and reimport."
                raise Denied("Duplicate")
            seen[phone] = len(items)
            state = "Ready"
        except Denied as e:
            state = str(e)
        items.append([i, phone, label[:80], state, data])
    need(items, "No rows found.")
    c.execute("delete from imports where expires<=now()")
    return first(
        c,
        "insert into imports(actor,records) values(%s,%s) returning id",
        actor,
        Jsonb(items),
    )["id"]


def commit(c, key, user, group, evidence):
    batch = first(
        c,
        "delete from imports where id::text=%s and actor=%s and expires>now() returning records",
        key,
        user,
    )
    need(batch, "Expired or already imported.")
    ready = [
        dict(phone=r[1], label=r[2], profile=r[4] if len(r) > 4 else {})
        for r in batch["records"]
        if r[3] == "Ready"
    ]
    return c.execute(
        """insert into contacts(phone,label,profile,category,evidence)
    select x.phone,x.label,x.profile,%s,%s from jsonb_to_recordset(%s) x(phone text,label text,profile jsonb)
    where not exists(select from permissions p where p.destination=x.phone and p.suppressed)
    and not exists(select from optouts o where o.phone=x.phone and o.active)
    on conflict do nothing""",
        (group, evidence, Jsonb(ready)),
    ).rowcount
