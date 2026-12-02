# Name match

Left rows: 14. Right rows: 14. Left rows with no match: 3. Right rows not matched: 4.

| level | rows | meaning |
|---|---|---|
| exact | 1 | same text |
| spelling | 8 | same name, different spelling (diacritics, alef/hamza, ya, ta marbuta, digits, عبد joined) |
| word_order | 1 | same words in a different order |
| phone_only | 1 | same phone, names differ (check by hand) |
| candidate | 1 | similar name, not identical (check by hand) |
| empty_name | 1 | left row without a name |

Only exact, spelling and word_order are strong matches. phone_only and candidate rows are suggestions:
two different people can share a phone or have similar names. Suggested rows still appear in the unmatched files
so they are reviewed, and each right row is suggested at most once. Nothing was merged or changed.
Similarity threshold for candidates: 0.88.
