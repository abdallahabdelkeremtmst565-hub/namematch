#!/usr/bin/env python3
"""namematch: match and de-duplicate names across Excel/CSV files when the Arabic spelling differs.
Standard library only.

  namematch.py match --left L --right R --left-name COL --right-name COL [--left-phone COL --right-phone COL] --out DIR
  namematch.py dupes --file F --name COL [--phone COL] --out DIR

It lists matches and candidates for you to confirm. It never merges or changes your files.
Inputs: .csv or .xlsx (first sheet).
"""
import argparse, contextlib, csv, io, json, os, re, sys, zipfile, posixpath, zlib
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation

__version__ = "0.1.10"
AR = str.maketrans("٠١٢٣٤٥٦٧٨٩٫٬", "0123456789.,")
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}


class UserError(Exception):
    pass


def clip(v, n=200):
    """Shorten an untrusted value for messages and finding details; flatten control characters."""
    v = re.sub(r"[\x00-\x1f\x7f]+", " ", str(v))
    return v if len(v) <= n else v[:n] + f"... ({len(v) - n} more characters)"


# ---------- reading ----------
# Limits. Tests and users can change them on the module (storecheck.MAX_ROWS = ...).
MAX_FILE_MB = 50        # size of the file on disk
MAX_PART_MB = 100       # decompressed size of any one part inside an .xlsx
MAX_ROWS = 200000       # data rows per file
MAX_CELLS = 3000000     # rows x columns
WARNINGS = []           # notes about the files just read (shown on screen and in summary.md)
MAX_DATA_MB = 200       # total text in all cells of one file (memory budget)
MAX_COLS = 1000
MAX_SHARED_STRINGS = 1000000


def _limit(n_mb):
    return int(n_mb * 1024 * 1024)


class _Capped:
    """File-like wrapper that refuses to hand out more than `cap` bytes."""

    def __init__(self, f, cap, label):
        self.f, self.left, self.label, self.tail = f, cap, label, b""

    def read(self, n=-1):
        data = self.f.read(65536 if n is None or n < 0 else min(n, 65536))
        window = self.tail + data
        if b"<!DOCTYPE" in window or b"<!ENTITY" in window:
            raise UserError(f"{self.label}: contains a DOCTYPE/entity declaration, refusing to read it")
        self.tail = window[-16:]
        self.left -= len(data)
        if self.left < 0:
            raise UserError(f"{self.label}: more than {MAX_PART_MB} MB after unzipping, refusing to read it")
        return data

    def close(self):
        self.f.close()


def _col(ref):
    m = re.match(r"[A-Z]+", ref or "")
    if not m or len(m.group(0)) > 3:
        raise ValueError("bad cell reference")
    n = 0
    for ch in m.group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def _xml_stream(z, name, path):
    info = z.getinfo(name)
    if info.file_size > _limit(MAX_PART_MB):
        raise UserError(f"{path}: part {name} is {info.file_size // 1048576} MB after unzipping (limit {MAX_PART_MB} MB)")
    with z.open(name) as head:  # quick refusal; the stream wrapper checks every byte as well
        if b"<!DOCTYPE" in head.read(65536):
            raise UserError(f"{path}: part {name} contains a DOCTYPE declaration, refusing to read it")
    return _Capped(z.open(name), _limit(MAX_PART_MB), f"{path}:{name}")


META_MAX_MB = 2  # workbook.xml and its relationships are tiny; anything bigger is refused, never read


def _read_meta(z, name, path):
    """Read a small workbook metadata part with the same protections as the data parts:
    declared size and real bytes are capped, DOCTYPE/entity declarations refused."""
    cap = _limit(META_MAX_MB)
    if z.getinfo(name).file_size > cap:
        raise UserError(f"{clip(path)}: part {name} is larger than {META_MAX_MB} MB after unzipping, refusing to read it")
    buf, total = [], 0
    with z.open(name) as f:
        while True:
            c = f.read(65536)
            if not c:
                break
            total += len(c)
            if total > cap:
                raise UserError(f"{clip(path)}: part {name} is larger than {META_MAX_MB} MB after unzipping, refusing to read it")
            buf.append(c)
    data = b"".join(buf)
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise UserError(f"{clip(path)}: part {name} contains a DOCTYPE/entity declaration, refusing to read it")
    return data


def _first_sheet(z, names, path):
    """The workbook's first tab, found through workbook.xml and its relationships. If that cannot be
    resolved the file is refused: guessing by file name can read the wrong tab and give a wrong answer."""
    sheets = [n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n)]
    if not sheets:
        raise UserError(f"{clip(path)}: no worksheet found")
    if "xl/workbook.xml" not in names:
        if len(sheets) == 1:
            return sheets[0]
        raise UserError(f"{clip(path)}: the workbook has no tab list and several sheets, so the first tab cannot be told. Save it again as .xlsx or CSV")
    why = "tab list not found"
    try:
        wb = ET.fromstring(_read_meta(z, "xl/workbook.xml", path))
        first = wb.find("m:sheets/m:sheet", NS)
        rid = first.get("{%s}id" % NS["r"]) if first is not None else None
        if rid:
            rels = ET.fromstring(_read_meta(z, "xl/_rels/workbook.xml.rels", path))
            for rel in rels:
                if rel.get("Id") == rid:
                    t = posixpath.normpath((rel.get("Target") or "").lstrip("/"))
                    if not t.startswith("xl/"):
                        t = posixpath.normpath("xl/" + t)
                    if t in names:
                        return t
            why = "the first tab points to a sheet that is not in the file"
    except (ET.ParseError, OSError, KeyError, zipfile.BadZipFile, zlib.error, AttributeError) as e:
        why = f"workbook metadata unreadable ({type(e).__name__})"
    raise UserError(f"{clip(path)}: cannot tell which sheet is the first tab ({why}). Save it again as .xlsx or CSV rather than risk reading the wrong sheet")


def iter_xlsx(path):
    """Yield rows (lists of str) from the first sheet, with size caps and clean errors."""
    nof = 0
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        raise UserError(f"{path}: not a valid .xlsx file")
    try:
        with z:
            names = z.namelist()
            ss = []
            if "xl/sharedStrings.xml" in names:
                cur = None
                with contextlib.closing(_xml_stream(z, "xl/sharedStrings.xml", path)) as src:
                    for ev, el in ET.iterparse(src, events=("start", "end")):
                        if ev == "start" and el.tag == "{%s}si" % NS["m"]:
                            cur = []
                        elif ev == "end" and el.tag == "{%s}t" % NS["m"] and cur is not None:
                            cur.append(el.text or "")
                        elif ev == "end" and el.tag == "{%s}si" % NS["m"]:
                            ss.append("".join(cur or []))
                            cur = None
                            el.clear()
                            if len(ss) > MAX_SHARED_STRINGS:
                                raise UserError(f"{path}: more than {MAX_SHARED_STRINGS} shared strings")
            with contextlib.closing(_xml_stream(z, _first_sheet(z, names, path), path)) as src:
                for ev, r in ET.iterparse(src, events=("end",)):
                    if r.tag != "{%s}row" % NS["m"]:
                        continue
                    row, pos = [], 0
                    for c in r.findall("m:c", NS):
                        i = _col(c.get("r")) if c.get("r") else pos
                        if i >= MAX_COLS:
                            raise UserError(f"{path}: more than {MAX_COLS} columns")
                        row.extend([""] * (i - len(row)))
                        t, v = c.get("t"), c.find("m:v", NS)
                        if t == "inlineStr":
                            val = "".join(x.text or "" for x in c.iter("{%s}t" % NS["m"]))
                        elif v is None:
                            val = ""
                            if c.find("m:f", NS) is not None:
                                nof += 1   # a formula the file never calculated: its value is unknown, not empty
                        elif t == "s":
                            idx = int(v.text)
                            if idx < 0 or idx >= len(ss):
                                raise ValueError("shared string index out of range")
                            val = ss[idx]
                        else:
                            val = v.text or ""
                        if i < len(row):
                            row[i] = val
                        else:
                            row.append(val)
                        pos = i + 1
                    r.clear()
                    yield row
            if nof and (msg := f"{clip(path, 80)}: {nof} formula cell(s) have no saved result (the file was never calculated in Excel), so they are blank here and their value is unknown. Open the file in Excel, save it, and run again.") not in WARNINGS:
                WARNINGS.append(msg)
    except UserError:
        raise
    except (ET.ParseError, ValueError, KeyError, IndexError, TypeError, AttributeError,
            zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError) as e:
        raise UserError(f"{clip(path)}: damaged or unsupported .xlsx ({type(e).__name__}: {clip(e)})")


def _sniff_encoding(path):
    with open(path, "rb") as f:
        head = f.read(65536)
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return ["utf-16"]
    if b"\x00" in head:
        raise UserError(f"{path}: looks like a binary or UTF-16 file without a BOM. Save it as CSV UTF-8 and try again")
    import codecs
    dec = codecs.getincrementaldecoder("utf-8-sig")()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                dec.decode(chunk)
            dec.decode(b"", final=True)
        return ["utf-8-sig"]
    except UnicodeDecodeError:
        return ["cp1256"]


def iter_csv(path):
    encs = _sniff_encoding(path)
    for k, enc in enumerate(encs):
        try:
            with open(path, "r", encoding=enc, errors="strict", newline="") as f:
                sample = f.read(4096)
                f.seek(0)
                try:
                    dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
                except csv.Error:
                    dialect = csv.excel
                for row in csv.reader(f, dialect):
                    yield row
                return
        except UnicodeDecodeError:
            if k == len(encs) - 1:
                raise UserError(f"{path}: cannot decode the file text")
            continue
        except csv.Error as e:
            raise UserError(f"{clip(path)}: CSV problem ({clip(e)})")


def iter_rows(path):
    if not os.path.exists(path):
        raise UserError(f"file not found: {path}")
    if os.path.getsize(path) > _limit(MAX_FILE_MB):
        raise UserError(f"{path}: file is larger than {MAX_FILE_MB} MB, split it first")
    return iter_xlsx(path) if path.lower().endswith(".xlsx") else iter_csv(path)


def read_table(path, keep=None):
    """Return (header, list of dict rows). Row numbers count the rows that have data, header = row 1. Empty rows are skipped, so a number can be lower than the Excel row."""
    header, out, cells, seen, chars = None, [], 0, 0, 0
    # A cp1256 retry restarts the generator, so collect afresh each time it is created.
    for r in iter_rows(path):
        if not any(c.strip() for c in r):
            continue
        if header is None:
            header = [h.strip() for h in r]
            if len(header) > MAX_COLS:
                raise UserError(f"{path}: more than {MAX_COLS} columns")
            if header.count("") > 1:
                raise UserError(f"{clip(path)}: more than one column has no name in the header; name them so no data is lost")
            names = [h for h in header if h]
            dup = sorted({h for h in names if names.count(h) > 1})
            if dup:
                raise UserError(f"{clip(path)}: the column name \"{clip(dup[0], 80)}\" appears more than once; rename one so no data is lost")
            seen = 1
            continue
        seen += 1
        if len(out) >= MAX_ROWS:
            raise UserError(f"{path}: more than {MAX_ROWS} rows, split the file")
        cells += len(header)
        if cells > MAX_CELLS:
            raise UserError(f"{path}: more than {MAX_CELLS} cells, split the file")
        r = list(r) + [""] * (len(header) - len(r))
        vals = [c.strip() for c in r]
        chars += sum(len(v) for v in vals)
        if chars > MAX_DATA_MB * 1024 * 1024:
            raise UserError(f"{clip(path)}: more than {MAX_DATA_MB} MB of text in the cells, split the file")
        d = {h: v for h, v in zip(header, vals) if keep is None or h in keep}  # keep only the columns the caller needs
        d["\x00row"] = seen
        out.append(d)
    if header is None:
        raise UserError(f"{path}: file is empty")
    return header, out


def read_header(path):
    for r in iter_rows(path):
        if any(c.strip() for c in r):
            return [h.strip() for h in r]
    raise UserError(f"{path}: file is empty")


def load_map(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            m = json.load(f)
    except (OSError, ValueError) as e:
        raise UserError(f"cannot read map file {clip(path)}: {clip(e)}")
    if not isinstance(m, dict):
        raise UserError(f"map file {path}: top level must be a JSON object")
    return m


def map_get(m, path, *keys, kind=dict):
    """Fetch m[k1][k2]... with a clear error. Checks the final type."""
    cur = m
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            raise UserError(f'map file {path}: missing key "{"/".join(keys)}"')
        cur = cur[k]
    if not isinstance(cur, kind):
        raise UserError(f'map file {path}: "{"/".join(keys)}" must be a {kind.__name__}')
    return cur


def need(header, name, what, path):
    if name not in header:
        raise UserError(f'{clip(path)}: column "{clip(name, 80)}" ({what}) not found. Columns present: {clip(", ".join(header), 400)}')


SAFE_CELLS = True  # --raw turns this off
_NUMLIKE = re.compile(r"^[-+]?[\d.,]+$")


def safe_cell(v):
    """Stop spreadsheets from running a cell as a formula: prefix an apostrophe when
    it starts with = + - @ (or tab / CR) and is not a plain number."""
    if isinstance(v, str) and v and v[0] in "=+-@\t\r" and not _NUMLIKE.match(v.translate(AR)):
        return "'" + v
    return v


def _open_out(path, encoding="utf-8-sig"):
    """Open an output file without following a symlink swapped in after the guard (no-op where unsupported)."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    return os.fdopen(os.open(path, flags, 0o666), "w", newline="", encoding=encoding)


def refuse_overwrite(out_path, input_paths):
    """Refuse to write out_path when it is an input file, a hard link to one, or any symlink."""
    for inp in input_paths:
        if os.path.normcase(os.path.realpath(out_path)) == os.path.normcase(os.path.realpath(inp)):
            raise UserError(f"the output file {clip(out_path)} is your input file {clip(inp)}; choose a different --out folder so nothing is overwritten")
        try:
            if os.path.samefile(out_path, inp):
                raise UserError(f"the output file {clip(out_path)} is your input file {clip(inp)} (hard link); choose a different --out folder")
        except OSError:
            pass
    if os.path.islink(out_path):
        raise UserError(f"{clip(out_path)}: a symlink already exists there; refusing to write through it")


def write_csv(path, header, rows, inputs=()):
    refuse_overwrite(path, inputs)
    with _open_out(path) as f:
        w = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (safe_cell(v) if SAFE_CELLS else v) for k, v in r.items()})



# ---------- Arabic-aware normalisation ----------
_TASHKEEL = re.compile("[\u064b-\u065f\u0670\u06d6-\u06ed\u0640]")  # marks, superscript alef, tatweel
_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ئ": "ي", "ؤ": "و", "ة": "ه",
                      "ی": "ي", "ې": "ي", "ک": "ك", "ھ": "ه", "ہ": "ه", "ۀ": "ه"})
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)
_TITLES = {"الاستاذ", "الاستاذه", "دكتور", "دكتوره", "د", "م", "مهندس", "مهندسه", "الحاج", "الحاجه",
           "mr", "mrs", "ms", "dr", "eng"}


MAX_NORM = 300  # cap per name so one huge cell cannot make each comparison expensive


def norm_name(s, drop_titles=True):
    """Spelling-insensitive form of a name: no diacritics or tatweel, one form of alef / ya / ta marbuta,
    Arabic digits to ASCII, 'عبد الرحمن' joined as 'عبدالرحمن', Latin lower case, single spaces."""
    s = str(s).translate(AR)
    s = _TASHKEEL.sub("", s).translate(_MAP).lower()
    s = _PUNCT.sub(" ", s.replace("_", " "))
    toks = [t for t in s.split() if t]
    if drop_titles:
        # multi-letter titles go anywhere; one-letter titles (د, م) only at the start, so "محمد د علي" and "محمد م علي" stay different
        k = 0
        while k < len(toks) and toks[k] in _TITLES:
            k += 1
        toks = [t for t in toks[k:] if t not in _TITLES or len(t) == 1] or toks
    out, i = [], 0
    while i < len(toks):
        if toks[i] in ("عبد", "عبدال") and i + 1 < len(toks):  # عبد + الله / الرحمن ...
            out.append(toks[i] + toks[i + 1]); i += 2
        else:
            out.append(toks[i]); i += 1
    return " ".join(out)


def norm_phone(s, cc="20"):
    d = re.sub(r"\D", "", str(s).translate(AR))
    if d.startswith("00"):
        d = d[2:]
    if cc and d.startswith(cc) and len(d) - len(cc) >= 8:
        d = d[len(cc):]
    d = d.lstrip("0")
    return d if len(d) >= 8 else ""


def grams(s):
    s = f" {s} "
    return {s[i:i + 3] for i in range(len(s) - 2)}


def sim(a, b):
    """0..1 similarity, best of plain and word-order-insensitive."""
    from difflib import SequenceMatcher
    r = SequenceMatcher(None, a, b).ratio()
    sa, sb = " ".join(sorted(a.split())), " ".join(sorted(b.split()))
    return max(r, SequenceMatcher(None, sa, sb).ratio()) if (sa != a or sb != b) else r


MAX_POSTING = 1000       # ignore trigrams that appear in more than this many names
MAX_COMPARISONS = 20000000


class Index:
    """Trigram index over normalised names, to avoid comparing every pair."""

    def __init__(self, names):
        self.names = names
        self.post = {}
        for i, n in enumerate(names):
            for g in grams(n):
                self.post.setdefault(g, []).append(i)
        self.work = 0

    def candidates(self, name, min_share=2):
        from collections import Counter
        c = Counter()
        for g in grams(name):
            p = self.post.get(g)
            if p and len(p) <= MAX_POSTING:
                c.update(p)
        out = [i for i, n in c.items() if n >= min_share]
        self.work += len(out)
        if self.work > MAX_COMPARISONS:
            raise UserError(f"more than {MAX_COMPARISONS} name comparisons needed, split the files first")
        return out


def load(path, name_col, phone_col):
    h, rows = read_table(path, keep={c for c in (name_col, phone_col) if c})
    need(h, name_col, "name", path)
    if phone_col:
        need(h, phone_col, "phone", path)
    out = []
    for r in rows:
        # keep only what the matcher needs, so a wide file does not sit in memory twice
        norm = norm_name(r[name_col])[:MAX_NORM]
        out.append({"\x00row": r["\x00row"], "\x00name": r[name_col], "\x00norm": norm,
                    "\x00toks": " ".join(sorted(norm.split())),
                    "\x00phone": norm_phone(r[phone_col]) if phone_col else "",
                    "\x00rawphone": r[phone_col] if phone_col else ""})
    return out


# ---------- match ----------
def do_match(a):
    del WARNINGS[:]
    L = load(a.left, a.left_name, a.left_phone)
    R = load(a.right, a.right_name, a.right_phone)
    by_norm, by_toks, by_phone, by_raw = {}, {}, {}, {}
    for j, r in enumerate(R):
        if r["\x00norm"]:
            by_norm.setdefault(r["\x00norm"], []).append(j)
            by_toks.setdefault(r["\x00toks"], []).append(j)
        if r["\x00phone"]:
            by_phone.setdefault(r["\x00phone"], []).append(j)
        by_raw.setdefault(re.sub(r"\s+", " ", r["\x00name"]).strip(), []).append(j)
    idx = Index([r["\x00norm"] for r in R])
    rows, used_r, matched_l, suggested_r = [], set(), set(), set()

    def emit(i, j, level, score, note=""):
        l, r = L[i], R[j]
        rows.append({"level": level, "score": f"{score:.2f}", "left_row": l["\x00row"], "left_name": clip(l["\x00name"], 120),
                     "left_phone": clip(l["\x00rawphone"], 40),
                     "right_row": r["\x00row"], "right_name": clip(r["\x00name"], 120),
                     "right_phone": clip(r["\x00rawphone"], 40), "note": clip(note, 200)})

    # Pass 1: strong matches for every left row. Pass 2: suggestions, which never use a right row that
    # any left row matched strongly, whatever order the files are in.
    pending = []
    for i, l in enumerate(L):
        if not l["\x00norm"]:
            rows.append({"level": "empty_name", "score": "", "left_row": l["\x00row"], "left_name": "", "left_phone": "",
                         "right_row": "", "right_name": "", "right_phone": "", "note": "left row has no name"})
            matched_l.add(i)
            continue
        raw = re.sub(r"\s+", " ", l["\x00name"]).strip()
        for level, table, k in (("exact", by_raw, raw), ("spelling", by_norm, l["\x00norm"]), ("word_order", by_toks, l["\x00toks"])):
            js = table.get(k)
            if js and level == "exact" and len(by_norm.get(l["\x00norm"], [])) > 1:
                js = by_norm[l["\x00norm"]]  # other spellings of the same name exist on the right
            if js:
                note = "" if len(js) == 1 else f"ambiguous: {len(js)} right rows have this name"
                for j in js:
                    emit(i, j, level if len(js) == 1 else "ambiguous_" + level, 1.0, note)
                    used_r.add(j)
                matched_l.add(i)
                break
        else:
            pending.append(i)
    # Suggestions are not matches: suggested rows stay in the unmatched files for review, and a right
    # row is suggested at most once (the first left row, in file order, that reaches it).
    for i in pending:
        l = L[i]
        taken = used_r | suggested_r
        js = [j for j in (by_phone.get(l["\x00phone"], []) if l["\x00phone"] else []) if j not in taken]
        if js:
            for j in js:
                emit(i, j, "phone_only", sim(l["\x00norm"], R[j]["\x00norm"]), "same phone, names differ: confirm by hand")
                suggested_r.add(j)
            continue
        cand_js = idx.candidates(l["\x00norm"]) or idx.candidates(l["\x00norm"], min_share=1)  # retry looser so short names sharing one trigram are still scored
        cands = sorted(((sim(l["\x00norm"], R[j]["\x00norm"]), j) for j in cand_js if j not in taken), reverse=True)
        cands = [(sc, j) for sc, j in cands if sc >= a.threshold][:3]
        for sc, j in cands:
            emit(i, j, "candidate", sc, "similar, not identical: confirm by hand")
            suggested_r.add(j)
    ul = [l for i, l in enumerate(L) if i not in matched_l]
    ur = [r for j, r in enumerate(R) if j not in used_r]
    del idx  # free the trigram index before the output phase
    os.makedirs(a.out, exist_ok=True)
    H = ["level", "score", "left_row", "left_name", "left_phone", "right_row", "right_name", "right_phone", "note"]
    write_csv(os.path.join(a.out, "matches.csv"), H, rows, [a.left, a.right])
    write_csv(os.path.join(a.out, "unmatched_left.csv"), ["row", "name", "phone"],
              [{"row": l["\x00row"], "name": clip(l["\x00name"], 120), "phone": clip(l["\x00rawphone"], 40)} for l in ul], [a.left, a.right])
    write_csv(os.path.join(a.out, "unmatched_right.csv"), ["row", "name", "phone"],
              [{"row": r["\x00row"], "name": clip(r["\x00name"], 120), "phone": clip(r["\x00rawphone"], 40)} for r in ur], [a.left, a.right])
    counts = {}
    for r in rows:
        counts[r["level"]] = counts.get(r["level"], 0) + 1
    lines = ["# Name match", "", f"Left rows: {len(L)}. Right rows: {len(R)}. Left rows with no match: {len(ul)}. Right rows not matched: {len(ur)}.", "",
             "| level | rows | meaning |", "|---|---|---|"]
    meaning = {"exact": "same text", "spelling": "same name, different spelling (diacritics, alef/hamza, ya, ta marbuta, digits, عبد joined)",
               "word_order": "same words in a different order", "phone_only": "same phone, names differ (check by hand)",
               "candidate": "similar name, not identical (check by hand)", "empty_name": "left row without a name"}
    for k in ["exact", "spelling", "word_order", "phone_only", "candidate", "ambiguous_exact", "ambiguous_spelling",
              "ambiguous_word_order", "empty_name"]:
        if k in counts:
            lines.append(f"| {k} | {counts[k]} | {meaning.get(k.replace('ambiguous_', ''), '')}{' (several right rows)' if k.startswith('ambiguous') else ''} |")
    for w in WARNINGS:
        lines += ["", "Warning: " + w]
        print("warning:", w, file=sys.stderr)
    lines += ["", "Only exact, spelling and word_order are strong matches. phone_only and candidate rows are suggestions:",
              "two different people can share a phone or have similar names. Suggested rows still appear in the unmatched files",
              "so they are reviewed, and each right row is suggested at most once. Nothing was merged or changed.",
              f"Similarity threshold for candidates: {a.threshold}.", ""]
    sm = os.path.join(a.out, "summary.md")
    refuse_overwrite(sm, [a.left, a.right])
    with _open_out(sm, encoding="utf-8") as f:
        f.write("\n".join(lines))
    print("\n".join(lines))


# ---------- dupes ----------
def do_dupes(a):
    del WARNINGS[:]
    R = load(a.file, a.name, a.phone)
    parent = list(range(len(R)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]; x = parent[x]
        return x

    reason = {}
    def union(i, j, why):
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri
        reason.setdefault(i, set()).add(why); reason.setdefault(j, set()).add(why)

    for table, why in (("\x00norm", "same name, spelling differs or equal"), ("\x00toks", "same words, different order")):
        seen = {}
        for i, r in enumerate(R):
            k = r[table]
            if not k:
                continue
            if k in seen:
                if table == "\x00toks" and R[seen[k]]["\x00norm"] == r["\x00norm"]:
                    continue  # already joined as the same name
                union(seen[k], i, why)
            else:
                seen[k] = i
    phones = {}
    for i, r in enumerate(R):
        if r["\x00phone"]:
            phones.setdefault(r["\x00phone"], []).append(i)
    groups = {}
    for i in range(len(R)):
        groups.setdefault(find(i), []).append(i)
    out, gid = [], 0
    for members in groups.values():
        if len(members) < 2:
            continue
        gid += 1
        for i in members:
            r = R[i]
            why = sorted(reason.get(i, []))
            if r["\x00phone"] and any(j != i and find(j) == find(i) for j in phones[r["\x00phone"]]):
                why.append("same phone")
            out.append({"group": gid, "row": r["\x00row"], "name": clip(r["\x00name"], 120), "phone": clip(r["\x00rawphone"], 40),
                        "why": "; ".join(why)})
    shared = []
    for ph, js in phones.items():
        if len(js) > 1 and len({find(j) for j in js}) > 1:
            for j in js:
                shared.append({"phone": clip(R[j]["\x00rawphone"], 40), "row": R[j]["\x00row"], "name": clip(R[j]["\x00name"], 120)})
    idx = Index([r["\x00norm"] for r in R])
    pairs = []
    for i, r in enumerate(R):
        if not r["\x00norm"]:
            continue
        for j in idx.candidates(r["\x00norm"]):
            if j > i and find(i) != find(j):
                sc = sim(r["\x00norm"], R[j]["\x00norm"])
                if sc >= a.threshold:
                    pairs.append({"score": f"{sc:.2f}", "row_a": r["\x00row"], "name_a": clip(r["\x00name"], 120),
                                  "row_b": R[j]["\x00row"], "name_b": clip(R[j]["\x00name"], 120)})
    pairs.sort(key=lambda p: -float(p["score"]))
    del idx  # free the trigram index before the output phase
    os.makedirs(a.out, exist_ok=True)
    write_csv(os.path.join(a.out, "duplicate_groups.csv"), ["group", "row", "name", "phone", "why"], out, [a.file])
    write_csv(os.path.join(a.out, "shared_phones.csv"), ["phone", "row", "name"], shared, [a.file])
    write_csv(os.path.join(a.out, "possible_pairs.csv"), ["score", "row_a", "name_a", "row_b", "name_b"], pairs, [a.file])
    lines = ["# Duplicate check", "", f"Rows read: {len(R)}. Groups of the same person: {gid} ({len(out)} rows). Possible pairs to confirm: {len(pairs)}. Rows sharing a phone with a different name: {len(shared)}.", "",
             "Groups join rows with the same name (ignoring spelling differences) or the same words in another order.",
             "Possible pairs are similar names that are not in a group. shared_phones.csv lists different names on one phone",
             "(often one family or office number, so they are not grouped). Nothing was merged or deleted.", ""]
    for w in WARNINGS:
        lines += ["Warning: " + w, ""]
        print("warning:", w, file=sys.stderr)
    sm = os.path.join(a.out, "summary.md")
    refuse_overwrite(sm, [a.file])
    with _open_out(sm, encoding="utf-8") as f:
        f.write("\n".join(lines))
    print("\n".join(lines))


def main(argv=None):
    p = argparse.ArgumentParser(prog="namematch", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=__version__)
    sp = p.add_subparsers(dest="cmd", required=True)
    m = sp.add_parser("match")
    for x in ("left", "right", "left-name", "right-name", "out"):
        m.add_argument("--" + x, required=True)
    for x in ("left-phone", "right-phone"):
        m.add_argument("--" + x)
    d = sp.add_parser("dupes")
    for x in ("file", "name", "out"):
        d.add_argument("--" + x, required=True)
    d.add_argument("--phone")
    for q in (m, d):
        q.add_argument("--threshold", type=float, default=0.88, help="similarity for candidates, 0.5 to 1 (default 0.88)")
        q.add_argument("--raw", action="store_true", help="do not prefix formula-like cells (default prefixes them with an apostrophe)")
    a = p.parse_args(argv)
    if not (0.5 <= a.threshold <= 1.0):
        print("error: --threshold must be between 0.5 and 1", file=sys.stderr)
        return 2
    global SAFE_CELLS
    SAFE_CELLS = not a.raw
    try:
        (do_match if a.cmd == "match" else do_dupes)(a)
    except (KeyError, TypeError, AttributeError, ValueError) as e:
        print(f"error: unexpected problem with the input ({type(e).__name__}: {e})", file=sys.stderr)
        return 2
    except UserError as e:
        print("error:", e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
