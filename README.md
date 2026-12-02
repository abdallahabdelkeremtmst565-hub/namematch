# namematch

Match the same people across two Excel or CSV files when their Arabic names are spelled differently, and find duplicates inside one file. Free, offline, no install beyond Python. It only reads files you give it and writes new result files. It never merges, edits or deletes anything in your data.

## Who it is for

Anyone who keeps customer, student, staff or member lists in more than one sheet: a shop with an Excel customer list and a courier export, an office with an HR sheet and a payroll sheet, a freelancer cleaning a client's contact list. The same person is written `عبد الرحمن` in one file and `عبدالرحمن` in the other, `إبراهيم` or `ابراهيم`, `فاطمة` or `فاطمه`, with or without diacritics, with Arabic or Western digits, with the first and last name swapped. Excel lookups then fail and duplicates stay hidden. Public posts describe the same problem (see Evidence).

## What it does

`match` compares two files and lists, for each name on the left:

| level | meaning | strength |
|---|---|---|
| exact | same text | strong |
| spelling | same name, different spelling (diacritics, alef and hamza forms, ya / alef maqsura, ta marbuta, tatweel, digits, `عبد` + name joined, titles such as د. or م. dropped, Latin case) | strong |
| word_order | same words in another order | strong |
| phone_only | same phone number, different name | suggestion, check by hand |
| candidate | similar but not identical name | suggestion, check by hand |
| ambiguous_* | the name matches several rows on the other side | check by hand |

It also writes the rows of each file that matched nothing. Suggestions (phone_only and candidate) are not matches: those rows still appear in the unmatched files so they are reviewed, and each right-side row is suggested at most once. Phone numbers are compared in a normalised form (Arabic digits, `+20`, `0020`, leading zero ignored). Candidates are never treated as matches: two different people can have similar names or share a phone.

`dupes` finds groups of rows in one file that are the same person (same name ignoring spelling, or the same words in another order), lists similar-name pairs to confirm, and lists phone numbers shared by different names (often a family or office number, so they are not grouped).

## Try it in one minute

You need Python 3.9 or newer. In this folder:

```
python3 namematch.py match --left sample/customers_a.csv --right sample/customers_b.csv --left-name customer --right-name name --left-phone mobile --right-phone phone --out out_match
python3 namematch.py dupes --file sample/contacts.csv --name name --phone phone --out out_dupes
```

The sample is invented: 14 names on each side. `match` writes 13 rows to `matches.csv`: 1 exact, 8 spelling, 1 word_order, 1 phone_only, 1 candidate and 1 empty name; one left name and two right names matched nothing. Finished results are in `examples/output/`.

| left | right | level |
|---|---|---|
| عبد الرحمن سعيد | عبدالرحمن سعيد | spelling |
| مُحَمَّد حسن | محمد حسن | spelling |
| علي أحمد | احمد علي | word_order |
| منى عادل | منال عادل | phone_only (same phone) |
| سارة هاني | ساره هانيء | candidate (0.95) |

## Use it on your own files

1. Save each sheet as CSV or keep it as .xlsx (first sheet is read).
2. Pass the name column of each file (and the phone columns if you have them).
3. Read `matches.csv` and `summary.md`. Confirm the suggestions by hand. `--threshold 0.92` makes candidates stricter (default 0.88).

## Evidence this is a real problem

Public guides and forum threads: toolsahla.com/ar/blog/diacritics-names-column-excel-no-match/ (2026-09-21), accopro.net fuzzy matching in Power Query (2026-11-04), arabicfix.com/en/guides/normalize-arabic-for-search/ (2026-10-22), and an old Arabic Excel forum thread on name lookup problems (officena.net topic 47935).

## Be careful with

- Memory: measured on invented data, 100,000 rows against 100,000 rows with 8 columns each, a match run peaked at about 350 MB (Python 3.10, Linux). Only the name and phone columns are kept after reading. A file may hold up to 3,000,000 cells and 200 MB of cell text; bigger files are refused with a message to split them.
- The first sheet is found through the workbook's own tab list. If that cannot be resolved the file is refused, never guessed.
- Suggestions (phone_only, candidate) never use a right row that any left row matched strongly, in any file order.
- Built and tested on invented names only. Check the first real result by hand.
- Different people with similar names are possible, which is why only exact, spelling and word_order are called strong, and even those are for you to confirm.
- It does not transliterate between Arabic and Latin spelling (`Mohamed` vs `محمد`).
- Large files: names are compared through a trigram index, not every pair, so a very unusual typo can be missed. When nothing shares two trigrams the search retries looser so even short names sharing a single trigram are still scored.
- Output files are never written over your input files and never through a symlink. Each row keeps only the fields the matcher needs in memory, so a wide file does not sit in memory twice.

Details, limits and safety notes: `docs/REFERENCE.md`. License: MIT.
