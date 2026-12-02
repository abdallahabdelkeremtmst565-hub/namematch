# namematch: reference

```
python3 namematch.py match --left L --right R --left-name COL --right-name COL [--left-phone COL --right-phone COL] [--left-id COL --right-id COL] [--threshold 0.88] --out DIR [--raw]
python3 namematch.py dupes --file F --name COL [--phone COL] [--threshold 0.88] --out DIR [--raw]
```

Standard library only (written and tested on Python 3.10; CI runs 3.9 to 3.13). Inputs: CSV (UTF-8, UTF-16 with BOM, Windows-1256; comma, semicolon or tab) and xlsx (the first tab, by workbook tab order).

## Output

`match`: `matches.csv` (level, score, left and right row numbers, names, phones, note), `unmatched_left.csv`, `unmatched_right.csv` (original text), `summary.md`. Suggestions (phone_only, candidate) never consume a record: suggested rows stay in the unmatched files for review, and a right-side row is suggested at most once.
`dupes`: `duplicate_groups.csv`, `possible_pairs.csv`, `shared_phones.csv`, `summary.md`.
Row numbers count rows that have data (header is row 1); empty rows are skipped, so a number can be lower than the Excel row.

## Normalisation

Removed: diacritics (U+064B to U+065F, U+0670), small Quranic marks, tatweel. Mapped: أ إ آ ٱ to ا, ى ئ to ي, ؤ to و, ة to ه, Persian ی ک ھ to their Arabic forms. Arabic-Indic digits to 0 to 9, Latin to lower case, punctuation to spaces, spaces collapsed. `عبد` followed by a word is joined to it. Titles (الأستاذ, دكتور, مهندس, الحاج, Mr, Dr, Eng...) are dropped anywhere in the name. The one-letter titles د and م are dropped only at the start, so "محمد د علي" and "محمد م علي" stay different people. السيد and السيده are not titles here: in Egyptian data they are usually given names, so they are kept. A name that is only a title is kept. A normalized name is cut to 300 characters.
The spelling level uses this form. word_order compares the sorted words. Candidates use the best of plain and word-order-insensitive similarity (difflib).

Phones: digits only, `00` prefix removed, the `20` country code removed when at least 8 digits remain (so `+2012345678` matches `12345678`), leading zeros removed, at least 8 digits left, otherwise the phone is ignored.

## Ambiguous matches

When a name matches several rows on the other side, every one of those right rows is marked as used. They leave `unmatched_right.csv` and show up only as `ambiguous_*` rows in `matches.csv`.

## Limits and safety

- Size limits: 50 MB file, 100 MB per unzipped xlsx part (counted on real bytes), 200,000 rows, 5,000,000 cells, 1,000 columns. XML with a DOCTYPE or entity declaration is refused. Files are streamed.
- Candidate search uses a trigram index: trigrams present in more than 1,000 names are ignored, and more than 20,000,000 comparisons stops with a message to split the files.
- Output cells that start with `=`, `+`, `-` or `@` (not plain numbers) get an apostrophe. `--raw` turns this off.
- Names, column names and paths in messages and outputs are cut to a few hundred characters.

## Tests

`python3 -W error -m unittest discover -s tests` (48 tests). A test regenerates `examples/output/` and checks the README numbers.
