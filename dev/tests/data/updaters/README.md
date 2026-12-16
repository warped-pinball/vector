# Updaters as released

Every distinct `update.py` Vector has shipped since 1.0.0, copied unchanged
from the tags. `dev/tests/test_update_install.py` runs each one on the usual
update file as it is built today, to show that a board on any of these
releases can still update. Do not edit them.

| File | Releases that carry it |
| --- | --- |
| `1_0_0.py` | 1.0.0 to 1.2.0 |
| `1_3_1.py` | 1.3.1 to 1.3.10 (and the 1.3.0 betas) |
| `1_3_11_beta.py` | 1.3.11 to 1.4.0 betas only |
| `1_4_1.py` | 1.4.1 to 1.5.7 |
| `1_6_0.py` | 1.6.0 and 1.6.1 |
| `1_7_0.py` | 1.7.0 to 1.11.0 |
| `1_11_8.py` | 1.11.8 to 1.12.20 |
| `2_0_0_beta.py` | 2.0.0 betas only |
| `2_0_4.py` | 2.0.4 |
| `2_0_6_beta.py` | 2.0.6 betas up to the release before the compressed format |

Found with `git rev-parse <tag>:src/common/update.py` (`src/update.py` before
1.3.11) over every tag, keeping one copy of each distinct file.
