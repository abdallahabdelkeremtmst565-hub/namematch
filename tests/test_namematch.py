import re, csv, json, os, sys, tempfile, time, unittest, zipfile
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import namematch as nm

ROOT = os.path.join(os.path.dirname(__file__), "..")
S = lambda *p: os.path.join(ROOT, *p)


def rd(path):
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def match(d, left, right, *extra):
    return nm.main(["match", "--left", left, "--right", right, "--left-name", "customer", "--right-name", "name",
                    "--left-phone", "mobile", "--right-phone", "phone", "--out", d, *extra])


def sample_match():
    d = tempfile.mkdtemp()
    assert match(d, S("sample/customers_a.csv"), S("sample/customers_b.csv")) == 0
    return d


class Norm(unittest.TestCase):
    def test_one_letter_title_only_at_start(self):
        self.assertNotEqual(nm.norm_name("محمد د علي"), nm.norm_name("محمد م علي"))
        self.assertEqual(nm.norm_name("د محمد علي"), "محمد علي")
        self.assertEqual(nm.norm_name("محمد دكتور علي"), "محمد علي")

    def test_elsayed_is_a_name(self):
        self.assertNotEqual(nm.norm_name("السيد أحمد محمود"), nm.norm_name("أحمد محمود"))
        self.assertNotEqual(nm.norm_name("السيدة منى"), nm.norm_name("منى"))
        self.assertEqual(nm.norm_name("الاستاذ أحمد محمود"), nm.norm_name("أحمد محمود"))

    def test_elsayed_not_strong_match(self):
        d = tempfile.mkdtemp()
        l, r = os.path.join(d, "l.csv"), os.path.join(d, "r.csv")
        Path(l).write_text("customer,mobile\nالسيد أحمد محمود,\n", encoding="utf-8")
        Path(r).write_text("name,phone\nأحمد محمود,\n", encoding="utf-8")
        self.assertEqual(match(os.path.join(d, "o"), l, r), 0)
        levels = {x["level"] for x in rd(os.path.join(d, "o", "matches.csv"))}
        self.assertFalse(levels & {"exact", "spelling", "word_order"})

    def test_short_phone_with_country_code(self):
        self.assertEqual(nm.norm_phone("+2012345678"), "12345678")
        self.assertEqual(nm.norm_phone("+201012345678"), nm.norm_phone("01012345678"))

    def test_norm_capped(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, "a.csv")
        with open(p, "w", encoding="utf-8") as f:
            f.write("name\n" + "ا" * 5000 + "\n")
        self.assertLessEqual(len(nm.load(p, "name", None)[0]["\x00norm"]), 300)

    def test_spelling_pairs_equal(self):
        pairs = [("محمد", "مُحَمَّد"), ("إبراهيم", "ابراهيم"), ("أحمد", "احمد"), ("آمنة", "امنه"), ("مصطفى", "مصطفي"),
                 ("فاطمة", "فاطمه"), ("عبد الرحمن", "عبدالرحمن"), ("عبد الله", "عبدالله"), ("مؤمن", "مومن"), ("هاني", "هانئ"),
                 ("محـــمد", "محمد"), ("Omar  ALI", "omar ali"), ("د. كريم", "كريم"), ("أحمد ١٢", "احمد 12")]
        for a, b in pairs:
            self.assertEqual(nm.norm_name(a), nm.norm_name(b), (a, b))

    def test_different_names_stay_different(self):
        for a, b in [("محمد", "محمود"), ("حسين", "حسن"), ("علي", "على احمد"), ("سعيد", "سعد")]:
            self.assertNotEqual(nm.norm_name(a), nm.norm_name(b), (a, b))

    def test_title_only_name_kept(self):
        self.assertEqual(nm.norm_name("د"), "د")

    def test_phone(self):
        for s in ["01012345678", "+20 101 234 5678", "0101-234-5678", "٠١٠١٢٣٤٥٦٧٨", "0020 1012345678", "1012345678"]:
            self.assertEqual(nm.norm_phone(s), "1012345678", s)
        for s in ["", "123", "n/a"]:
            self.assertEqual(nm.norm_phone(s), "", s)

    def test_sim(self):
        self.assertEqual(nm.sim("احمد علي", "علي احمد"), 1.0)
        self.assertLess(nm.sim("محمد", "محمود"), 0.9)


class Match(unittest.TestCase):
    def levels(self):
        d = sample_match()
        return {r["left_name"]: r["level"] for r in rd(d + "/matches.csv")}, d

    def test_levels(self):
        lv, _ = self.levels()
        self.assertEqual(lv["أحمد محمد علي"], "exact")
        self.assertEqual(lv["عبد الرحمن سعيد"], "spelling")
        self.assertEqual(lv["مُحَمَّد حسن"], "spelling")
        self.assertEqual(lv["علي أحمد"], "word_order")
        self.assertEqual(lv["منى عادل"], "phone_only")
        self.assertEqual(lv["سارة هاني"], "candidate")
        self.assertEqual(lv["د. كريم سعيد"], "spelling")

    def test_unmatched(self):
        _, d = self.levels()
        # suggestions are not matches: the phone_only and candidate rows stay in the unmatched files for review
        self.assertEqual([r["name"] for r in rd(d + "/unmatched_left.csv")], ["منى عادل", "سارة هاني", "يوسف نبيل"])
        self.assertEqual([r["name"] for r in rd(d + "/unmatched_right.csv")], ["منال عادل", "ساره هانيء", "ياسر فهمي", "ياسر فهمى"])
        self.assertEqual(rd(d + "/unmatched_left.csv")[2]["phone"], "01011110000")  # original text, not normalised

    def test_right_row_suggested_at_most_once(self):
        d = tempfile.mkdtemp()
        l, r = os.path.join(d, "l.csv"), os.path.join(d, "r.csv")
        Path(l).write_text("customer,mobile\nعلي حسن محمد,\nعلي حسن محمود,\nعلي حسن محمود س,\n", encoding="utf-8")
        Path(r).write_text("name,phone\nعلي حسن محمد ابراهيم,\n", encoding="utf-8")
        self.assertEqual(match(os.path.join(d, "o"), l, r, "--threshold", "0.5"), 0)
        rows = [x for x in rd(os.path.join(d, "o", "matches.csv")) if x["level"] == "candidate"]
        self.assertEqual(len({x["right_row"] for x in rows}), len(rows))

    def test_fuzzy_fallback_scores_single_shared_trigram(self):
        # candidates sharing fewer than two trigrams used to be invisible
        d = tempfile.mkdtemp()
        l, r = os.path.join(d, "l.csv"), os.path.join(d, "r.csv")
        Path(l).write_text("customer,mobile\nabc,\n", encoding="utf-8")
        Path(r).write_text("name,phone\nxbc,\n", encoding="utf-8")
        self.assertEqual(match(os.path.join(d, "o"), l, r, "--threshold", "0.5"), 0)
        levels = {x["level"] for x in rd(os.path.join(d, "o", "matches.csv"))}
        self.assertIn("candidate", levels)

    def test_symlink_output_refused(self):
        d = tempfile.mkdtemp()
        l, r = os.path.join(d, "l.csv"), os.path.join(d, "r.csv")
        Path(l).write_text("customer,mobile\nاحمد محمود,\n", encoding="utf-8")
        Path(r).write_text("name,phone\nاحمد محمود,\n", encoding="utf-8")
        out = os.path.join(d, "o")
        os.makedirs(out)
        os.symlink(l, os.path.join(out, "matches.csv"))
        self.assertEqual(match(out, l, r), 2)
        self.assertEqual(Path(l).read_text(encoding="utf-8"), "customer,mobile\nاحمد محمود,\n")

    def test_first_sheet_is_tab_order_not_filename_order(self):
        d = tempfile.mkdtemp()
        ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        rel = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'
        rid = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
        p = d + "/c.xlsx"
        hdr = "".join(f'<c r="{c}1" t="inlineStr"><is><t>{v}</t></is></c>' for c, v in zip("AB", ["customer", "mobile"]))
        row = "".join(f'<c r="{c}2" t="inlineStr"><is><t>{v}</t></is></c>' for c, v in zip("AB", ["احمد محمود", ""]))
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("xl/workbook.xml", f'<workbook {ns} {rid}><sheets>'
                       '<sheet name="First" sheetId="1" r:id="rId1"/></sheets></workbook>')
            z.writestr("xl/_rels/workbook.xml.rels", f'<Relationships {rel}>'
                       '<Relationship Id="rId1" Target="worksheets/sheet2.xml"/></Relationships>')
            z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData></sheetData></worksheet>")
            z.writestr("xl/worksheets/sheet2.xml",
                       f"<worksheet {ns}><sheetData><row r='1'>{hdr}</row><row r='2'>{row}</row></sheetData></worksheet>")
        h, rows = nm.read_table(p)
        self.assertEqual(h, ["customer", "mobile"])
        self.assertEqual(rows[0]["customer"], "احمد محمود")

    def test_loaded_rows_keep_only_needed_fields(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "w.csv")
        Path(p).write_text("customer,mobile,address,notes,extra1,extra2\nاحمد,010,x,y,z,w\n", encoding="utf-8")
        rows = nm.load(p, "customer", "mobile")
        self.assertEqual(set(rows[0]), {"\x00row", "\x00name", "\x00norm", "\x00toks", "\x00phone", "\x00rawphone"})

    def test_empty_name_row_reported_not_matched(self):
        lv, _ = self.levels()
        self.assertEqual(lv[""], "empty_name")

    def test_ambiguous(self):
        d = tempfile.mkdtemp()
        Path(d + "/a.csv").write_text("customer,mobile\nمحمد علي,\n", encoding="utf-8")
        Path(d + "/b.csv").write_text("name,phone\nمحمد علي,\nمحمّد علي,\n", encoding="utf-8")
        match(d, d + "/a.csv", d + "/b.csv")
        r = rd(d + "/matches.csv")
        self.assertEqual({x["level"] for x in r}, {"ambiguous_exact"})
        self.assertEqual(len(r), 2)

    def test_candidates_never_become_strong_and_threshold_respected(self):
        d = tempfile.mkdtemp()
        match(d, S("sample/customers_a.csv"), S("sample/customers_b.csv"), "--threshold", "0.99")
        self.assertNotIn("candidate", {r["level"] for r in rd(d + "/matches.csv")})

    def test_bad_threshold(self):
        d = tempfile.mkdtemp()
        self.assertEqual(match(d, S("sample/customers_a.csv"), S("sample/customers_b.csv"), "--threshold", "0.1"), 2)
        self.assertEqual(match(d, S("sample/customers_a.csv"), S("sample/customers_b.csv"), "--threshold", "2"), 2)

    def test_missing_column(self):
        d = tempfile.mkdtemp()
        rc = nm.main(["match", "--left", S("sample/customers_a.csv"), "--right", S("sample/customers_b.csv"), "--left-name", "nope",
                      "--right-name", "name", "--out", d])
        self.assertEqual(rc, 2)

    def test_phone_columns_optional(self):
        d = tempfile.mkdtemp()
        rc = nm.main(["match", "--left", S("sample/customers_a.csv"), "--right", S("sample/customers_b.csv"), "--left-name", "customer",
                      "--right-name", "name", "--out", d])
        self.assertEqual(rc, 0)
        self.assertNotIn("phone_only", {r["level"] for r in rd(d + "/matches.csv")})

    def test_formula_cells_prefixed(self):
        d = tempfile.mkdtemp()
        Path(d + "/a.csv").write_text("customer,mobile\n=HYPERLINK(1),\n", encoding="utf-8")
        Path(d + "/b.csv").write_text("name,phone\n=HYPERLINK(1),\n", encoding="utf-8")
        match(d, d + "/a.csv", d + "/b.csv")
        self.assertEqual(rd(d + "/matches.csv")[0]["left_name"], "'=HYPERLINK(1)")
        match(d, d + "/a.csv", d + "/b.csv", "--raw")
        self.assertEqual(rd(d + "/matches.csv")[0]["left_name"], "=HYPERLINK(1)")

    def test_long_names_clipped(self):
        d = tempfile.mkdtemp()
        big = "ا" * 3000
        Path(d + "/a.csv").write_text(f"customer,mobile\n{big},\n", encoding="utf-8")
        Path(d + "/b.csv").write_text(f"name,phone\n{big},\n", encoding="utf-8")
        match(d, d + "/a.csv", d + "/b.csv")
        self.assertLess(len(rd(d + "/matches.csv")[0]["left_name"]), 200)

    def test_xlsx_input(self):
        d = tempfile.mkdtemp()
        with open(S("sample/customers_a.csv"), encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))
        strings, cells = [], []
        for ri, row in enumerate(rows, 1):
            cs = ""
            for ci, v in enumerate(row):
                if v not in strings:
                    strings.append(v)
                cs += f'<c r="{chr(65+ci)}{ri}" t="s"><v>{strings.index(v)}</v></c>'
            cells.append(f'<row r="{ri}">{cs}</row>')
        ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        with zipfile.ZipFile(d + "/a.xlsx", "w") as z:
            z.writestr("xl/sharedStrings.xml", f"<sst {ns}>" + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
            z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>" + "".join(cells) + "</sheetData></worksheet>")
        self.assertEqual(match(d, d + "/a.xlsx", S("sample/customers_b.csv")), 0)
        self.assertEqual(len(rd(d + "/matches.csv")), 13)

    def test_many_rows_not_quadratic(self):
        d = tempfile.mkdtemp()
        names = [f"{a} {b}" for a in ["محمد", "احمد", "علي", "حسن", "خالد", "سعيد", "كريم", "عمر", "ياسر", "طارق"]
                 for b in ["سامي", "ماهر", "فؤاد", "نبيل", "رضا", "جمال", "وليد", "هشام", "عادل", "مجدي"]
                 for c in range(30)]
        Path(d + "/a.csv").write_text("customer,mobile\n" + "\n".join(f"{n} {i},{i}" for i, n in enumerate(names)) + "\n", encoding="utf-8")
        Path(d + "/b.csv").write_text("name,phone\n" + "\n".join(f"{n} {i},{i}" for i, n in enumerate(names)) + "\n", encoding="utf-8")
        t = time.time()
        self.assertEqual(match(d, d + "/a.csv", d + "/b.csv"), 0)
        self.assertLess(time.time() - t, 20)

    def test_comparison_cap(self):
        keep = nm.MAX_COMPARISONS
        try:
            nm.MAX_COMPARISONS = 0
            self.assertEqual(match(tempfile.mkdtemp(), S("sample/customers_a.csv"), S("sample/customers_b.csv")), 2)
        finally:
            nm.MAX_COMPARISONS = keep


class Dupes(unittest.TestCase):
    def run_it(self):
        d = tempfile.mkdtemp()
        self.assertEqual(nm.main(["dupes", "--file", S("sample/contacts.csv"), "--name", "name", "--phone", "phone", "--out", d]), 0)
        return d

    def test_groups(self):
        g = rd(self.run_it() + "/duplicate_groups.csv")
        by = {}
        for r in g:
            by.setdefault(r["group"], []).append(r["row"])
        self.assertEqual(sorted(by.values()), [["2", "3", "4", "5"], ["8", "9"]])

    def test_shared_phone_not_grouped_but_listed(self):
        d = self.run_it()
        self.assertEqual([r["row"] for r in rd(d + "/shared_phones.csv")], ["10", "11"])
        self.assertNotIn("10", [r["row"] for r in rd(d + "/duplicate_groups.csv")])

    def test_possible_pairs(self):
        p = rd(self.run_it() + "/possible_pairs.csv")
        self.assertEqual([(r["row_a"], r["row_b"]) for r in p], [("6", "7")])

    def test_without_phone_column(self):
        d = tempfile.mkdtemp()
        self.assertEqual(nm.main(["dupes", "--file", S("sample/contacts.csv"), "--name", "name", "--out", d]), 0)
        self.assertEqual(rd(d + "/shared_phones.csv"), [])


class Caps(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.keep = (nm.MAX_ROWS, nm.MAX_CELLS, nm.MAX_PART_MB, nm.MAX_FILE_MB)

    def tearDown(self):
        nm.MAX_ROWS, nm.MAX_CELLS, nm.MAX_PART_MB, nm.MAX_FILE_MB = self.keep

    def err(self, path):
        with self.assertRaises(nm.UserError) as cm:
            nm.read_table(path)
        return str(cm.exception)

    def raw_xlsx(self, name, sheet, sst=None):
        ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        p = self.d + "/" + name
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            if sst is not None:
                z.writestr("xl/sharedStrings.xml", sst)
            z.writestr("xl/worksheets/sheet1.xml", sheet.replace("NS", ns))
        return p

    def test_zip_bomb_part_refused(self):
        row = '<row r="1"><c r="A1" t="inlineStr"><is><t>' + "a" * 1000 + "</t></is></c></row>"
        p = self.raw_xlsx("bomb.xlsx", "<worksheet NS><sheetData>" + row * 3000 + "</sheetData></worksheet>")
        self.assertLess(os.path.getsize(p), 100000)
        nm.MAX_PART_MB = 1
        self.assertIn("after unzipping", self.err(p))

    def test_actual_bytes_counted_not_header(self):
        row = '<row r="1"><c r="A1" t="inlineStr"><is><t>' + "a" * 1000 + "</t></is></c></row>"
        p = self.raw_xlsx("b2.xlsx", "<worksheet NS><sheetData>" + row * 3000 + "</sheetData></worksheet>")
        nm.MAX_PART_MB = 0.002
        self.assertTrue(self.err(p))

    def test_row_cap(self):
        Path(self.d + "/r.csv").write_text("a,b\n" + "1,2\n" * 50, encoding="utf-8")
        nm.MAX_ROWS = 10
        self.assertIn("more than 10 rows", self.err(self.d + "/r.csv"))

    def test_cell_cap(self):
        Path(self.d + "/c.csv").write_text("a,b,c\n" + "1,2,3\n" * 50, encoding="utf-8")
        nm.MAX_CELLS = 30
        self.assertIn("cells", self.err(self.d + "/c.csv"))

    def test_file_size_cap(self):
        Path(self.d + "/f.csv").write_text("a\n" + "x\n" * 2000, encoding="utf-8")
        nm.MAX_FILE_MB = 0.001
        self.assertIn("larger than", self.err(self.d + "/f.csv"))

    def test_huge_csv_field(self):
        Path(self.d + "/h.csv").write_text("a,b\n" + "x" * 200000 + ",1\n", encoding="utf-8")
        self.assertIn("CSV problem", self.err(self.d + "/h.csv"))

    def test_too_many_columns_ref(self):
        p = self.raw_xlsx("w.xlsx", '<worksheet NS><sheetData><row r="1"><c r="ZZZ1" t="inlineStr"><is><t>x</t></is></c></row></sheetData></worksheet>')
        self.assertIn("columns", self.err(p))

    def test_cell_without_ref_ok(self):
        p = self.raw_xlsx("n.xlsx", '<worksheet NS><sheetData><row><c t="inlineStr"><is><t>a</t></is></c><c t="inlineStr"><is><t>b</t></is></c></row><row><c><v>1</v></c><c><v>2</v></c></row></sheetData></worksheet>')
        h, rows = nm.read_table(p)
        self.assertEqual((h, rows[0]["b"]), (["a", "b"], "2"))

    def test_sst_index_out_of_range_and_non_numeric(self):
        sst = '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>a</t></si></sst>'
        for bad in ("5", "x", "-1"):
            p = self.raw_xlsx("s.xlsx", f'<worksheet NS><sheetData><row r="1"><c r="A1" t="s"><v>{bad}</v></c></row></sheetData></worksheet>', sst)
            self.assertIn("damaged", self.err(p), bad)

    def test_broken_xml_and_not_zip(self):
        p = self.raw_xlsx("x.xlsx", "<worksheet><sheetData><row>")
        self.assertIn("damaged", self.err(p))
        Path(self.d + "/z.xlsx").write_bytes(b"not a zip")
        self.assertIn("not a valid", self.err(self.d + "/z.xlsx"))

    def test_doctype_refused(self):
        p = self.raw_xlsx("d.xlsx", '<!DOCTYPE x [<!ENTITY a "aaaa">]><worksheet NS><sheetData/></worksheet>')
        self.assertIn("DOCTYPE", self.err(p))

    def test_utf16_csv_with_bom(self):
        Path(self.d + "/u.csv").write_bytes("a,b\nمرحبا,2\n".encode("utf-16"))
        h, rows = nm.read_table(self.d + "/u.csv")
        self.assertEqual(rows[0]["a"], "مرحبا")

    def test_nul_bytes_refused(self):
        Path(self.d + "/n.csv").write_bytes(b"a,b\n1\x00,2\n")
        self.assertIn("binary", self.err(self.d + "/n.csv"))

    def test_cp1256_late_bad_byte_no_duplicate_rows(self):
        body = "a,b\n" + "1,2\n" * 20000 + "مرحبا,3\n"
        Path(self.d + "/l.csv").write_bytes(body.encode("cp1256"))
        h, rows = nm.read_table(self.d + "/l.csv")
        self.assertEqual(len(rows), 20001)
        self.assertEqual(rows[-1]["a"], "مرحبا")

    def test_header_reader_shares_logic(self):
        Path(self.d + "/t.csv").write_bytes("اسم;سعر\n".encode("cp1256"))
        self.assertEqual(nm.read_header(self.d + "/t.csv"), ["اسم", "سعر"])
        Path(self.d + "/e.csv").write_text("", encoding="utf-8")
        with self.assertRaises(nm.UserError):
            nm.read_header(self.d + "/e.csv")



class WorkedExample(unittest.TestCase):
    def test_committed_output_matches_fresh_run(self):
        d = tempfile.mkdtemp()
        match(d + "/m", S("sample/customers_a.csv"), S("sample/customers_b.csv"))
        nm.main(["dupes", "--file", S("sample/contacts.csv"), "--name", "name", "--phone", "phone", "--out", d + "/d"])
        for sub, name in (("m", "match"), ("d", "dupes")):
            for f in os.listdir(d + "/" + sub):
                self.assertEqual(Path(d, sub, f).read_bytes(), Path(S("examples/output"), name, f).read_bytes(), f)

    def test_readme_numbers(self):
        txt = Path(S("README.md")).read_text(encoding="utf-8")
        for needle in ("14 names", "13 rows"):
            self.assertIn(needle, txt)


class Round4(unittest.TestCase):
    def _run(self, left_rows, right_rows):
        d = tempfile.mkdtemp()
        l = os.path.join(d, "l.csv"); r = os.path.join(d, "r.csv")
        Path(l).write_text("customer,mobile\n" + "".join(f"{n},{m}\n" for n, m in left_rows), encoding="utf-8")
        Path(r).write_text("name,phone\n" + "".join(f"{n},{m}\n" for n, m in right_rows), encoding="utf-8")
        out = os.path.join(d, "o")
        self.assertEqual(match(out, l, r), 0)
        with open(os.path.join(out, "matches.csv"), encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))

    def test_strongly_matched_right_row_is_never_also_a_suggestion_in_any_order(self):
        left = [("منى عادل", "01011112222"), ("احمد علي", "01033334444")]
        right = [("منال عادل", "01011112222"), ("منى عادل", "01055556666")]  # right row 2 matches left row 1 strongly
        for order in (left, list(reversed(left))):
            rows = self._run(order, right)
            strong = {r["right_row"] for r in rows if r["level"] in ("exact", "spelling", "word_order")}
            sugg = {r["right_row"] for r in rows if r["level"] in ("phone_only", "candidate")}
            self.assertFalse(strong & sugg, (order, rows))

    def test_text_budget_refuses_huge_file(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "w.csv")
        Path(p).write_text("name\n" + "ابجد هوز\n" * 1000, encoding="utf-8")
        keep = nm.MAX_DATA_MB
        nm.MAX_DATA_MB = 0.001
        try:
            with self.assertRaises(nm.UserError):
                nm.read_table(p)
        finally:
            nm.MAX_DATA_MB = keep

    def test_id_options_are_gone(self):
        with self.assertRaises(SystemExit):
            nm.main(["match", "--left", "a", "--right", "b", "--left-name", "x", "--right-name", "y", "--out", "o", "--left-id", "id"])


class Round4b(unittest.TestCase):
    def test_uncached_formula_warns_in_summary(self):
        d = tempfile.mkdtemp(); p = d + "/l.xlsx"
        ns = "xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'"
        sheet = (f"<worksheet {ns}><sheetData><row r='1'><c r='A1' t='inlineStr'><is><t>customer</t></is></c></row>"
                 "<row r='2'><c r='A2'><f>CONCAT(\"a\",\"b\")</f></c></row></sheetData></worksheet>")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("xl/worksheets/sheet1.xml", sheet)
        r = d + "/r.csv"; Path(r).write_text("name\nabc\n", encoding="utf-8")
        out = d + "/o"
        self.assertEqual(nm.main(["match", "--left", p, "--right", r, "--left-name", "customer", "--right-name", "name", "--out", out]), 0)
        self.assertIn("no saved result", Path(out, "summary.md").read_text(encoding="utf-8"))

    def test_exact_and_candidate_never_share_a_right_row(self):
        d = tempfile.mkdtemp()
        l, r = d + "/l.csv", d + "/r.csv"
        Path(l).write_text("customer\nxbc defg\nabc defg\n", encoding="utf-8")
        Path(r).write_text("name\nabc defg\n", encoding="utf-8")
        out = d + "/o"
        nm.main(["match", "--left", l, "--right", r, "--left-name", "customer", "--right-name", "name", "--out", out, "--threshold", "0.5"])
        rows = list(csv.DictReader(open(out + "/matches.csv", encoding="utf-8-sig")))
        by = {}
        for x in rows:
            by.setdefault(x["right_row"], set()).add(x["level"])
        for lv in by.values():
            self.assertFalse(lv & {"exact", "spelling", "word_order"} and lv & {"candidate", "phone_only"}, rows)


class WarnOnce(unittest.TestCase):
    def test_same_file_both_sides_warns_once(self):
        d = tempfile.mkdtemp(); p = d + "/l.xlsx"
        ns = "xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'"
        sheet = (f"<worksheet {ns}><sheetData><row r='1'><c r='A1' t='inlineStr'><is><t>customer</t></is></c></row>"
                 "<row r='2'><c r='A2'><f>1+1</f></c></row></sheetData></worksheet>")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("xl/worksheets/sheet1.xml", sheet)
        out = d + "/o"
        nm.main(["match", "--left", p, "--right", p, "--left-name", "customer", "--right-name", "customer", "--out", out])
        self.assertEqual(Path(out, "summary.md").read_text(encoding="utf-8").count("no saved result"), 1)


class CiPinned(unittest.TestCase):
    def test_workflow_actions_pinned_to_sha(self):
        with open(os.path.join(ROOT, ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
            uses = re.findall(r"uses:\s*(\S+)", f.read())
        self.assertTrue(uses)
        for u in uses:
            self.assertRegex(u, r"@[0-9a-f]{40}$")


class ReaderEdges(unittest.TestCase):
    def read(self, text):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "x.csv")
        Path(p).write_text(text, encoding="utf-8")
        return p

    def test_duplicate_column_names_refused(self):
        with self.assertRaises(nm.UserError) as cm:
            nm.read_table(self.read("a,a\n1,2\n"))
        self.assertIn("appears more than once", str(cm.exception))

    def test_one_blank_column_name_ok_two_refused(self):
        h, rows = nm.read_table(self.read("a,\n1,2\n"))
        self.assertEqual(rows[0][""], "2")
        with self.assertRaises(nm.UserError) as cm:
            nm.read_table(self.read(",,x\n1,2,3\n"))
        self.assertIn("no name", str(cm.exception))

    def test_column_named_like_internal_keys_keeps_user_data(self):
        h, rows = nm.read_table(self.read("_row,_name,_norm,_id\nx,y,z,w\n"))
        self.assertEqual([rows[0][k] for k in h], ["x", "y", "z", "w"])
        self.assertEqual(rows[0]["\x00row"], 2)


class MetaBomb(unittest.TestCase):
    def _xlsx(self, workbook_xml):
        d = tempfile.mkdtemp()
        p = d + "/b.xlsx"
        ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("xl/workbook.xml", workbook_xml)
            z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData><row r='1'><c r='A1' t='inlineStr'><is><t>a</t></is></c></row></sheetData></worksheet>")
        return p

    def test_workbook_xml_bomb_refused_not_read(self):
        # cyber: a tiny xlsx whose workbook.xml inflates to hundreds of MB used to be read whole
        p = self._xlsx("<workbook>" + "<!-- -->" * 700000 + "</workbook>")
        self.assertLess(os.path.getsize(p), 100000)
        with self.assertRaises(nm.UserError) as cm:
            nm.read_table(p)
        self.assertIn("larger than", str(cm.exception))

    def test_workbook_xml_doctype_refused(self):
        p = self._xlsx('<!DOCTYPE x [<!ENTITY a "b">]><workbook/>')
        with self.assertRaises(nm.UserError):
            nm.read_table(p)

    def test_unresolved_first_tab_is_an_error_not_a_guess(self):
        p = self._xlsx("<workbook/>")  # a workbook.xml with no tab list: refuse, do not guess
        with self.assertRaises(nm.UserError):
            nm.read_table(p)
        # several sheets and no usable tab list: refuse
        d = tempfile.mkdtemp()
        q = d + "/two.xlsx"
        sh = "<worksheet xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'><sheetData><row r='1'><c r='A1' t='inlineStr'><is><t>%s</t></is></c></row></sheetData></worksheet>"
        with zipfile.ZipFile(q, "w") as z:
            z.writestr("xl/workbook.xml", "<workbook/>")
            z.writestr("xl/worksheets/sheet1.xml", sh % "one")
            z.writestr("xl/worksheets/sheet2.xml", sh % "two")
        with self.assertRaises(nm.UserError) as cm:
            nm.read_table(q)
        self.assertIn("first tab", str(cm.exception))

    def test_first_tab_follows_workbook_order_and_dangling_rel_errors(self):
        d = tempfile.mkdtemp()
        ns = "xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main' xmlns:r='http://schemas.openxmlformats.org/officeDocument/2006/relationships'"
        sh = "<worksheet xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'><sheetData><row r='1'><c r='A1' t='inlineStr'><is><t>%s</t></is></c></row></sheetData></worksheet>"
        def build(path, target):
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("xl/workbook.xml", f"<workbook {ns}><sheets><sheet name='First' sheetId='1' r:id='rId9'/></sheets></workbook>")
                z.writestr("xl/_rels/workbook.xml.rels", "<Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'><Relationship Id='rId9' Target='%s'/></Relationships>" % target)
                z.writestr("xl/worksheets/sheet1.xml", sh % "wrong")
                z.writestr("xl/worksheets/sheet2.xml", sh % "right")
        ok = d + "/ok.xlsx"; build(ok, "worksheets/sheet2.xml")
        h, _ = nm.read_table(ok)
        self.assertEqual(h, ["right"])
        bad = d + "/bad.xlsx"; build(bad, "worksheets/sheet9.xml")
        with self.assertRaises(nm.UserError):
            nm.read_table(bad)


if __name__ == "__main__":
    unittest.main()
