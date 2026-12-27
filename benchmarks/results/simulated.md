500 made-up runs of 20 steps per cell

| Shape | Method | Right answer | Proven | Proven, but without effect | Replays | Model calls |
|---|---|---|---|---|---|---|
| one step, redo nearly always works | binary search, any success of 8 | 100% | – | – | 35 | 368 |
| one step, redo nearly always works | binary search, half of 8 | 100% | – | – | 35 | 365 |
| one step, redo nearly always works | test every step, 8 replays | 100% | – | – | 160 | 1680 |
| one step, redo nearly always works | test every step, 8 replays, may say none | 100% | – | – | 160 | 1680 |
| one step, redo nearly always works | screen, bisect, confirm | 100% | – | – | 122 | 1335 |
| one step, redo nearly always works | Fathom | 100% | 100% | 0.0% | 29 | 281 |
| one step, redo works half the time | binary search, any success of 8 | 99% | – | – | 35 | 376 |
| one step, redo works half the time | binary search, half of 8 | 38% | – | – | 34 | 402 |
| one step, redo works half the time | test every step, 8 replays | 62% | – | – | 160 | 1680 |
| one step, redo works half the time | test every step, 8 replays, may say none | 52% | – | – | 160 | 1680 |
| one step, redo works half the time | screen, bisect, confirm | 81% | – | – | 139 | 1603 |
| one step, redo works half the time | Fathom | 99% | 94% | 0.0% | 76 | 656 |
| one step, redo rarely works | binary search, any success of 8 | 66% | – | – | 35 | 388 |
| one step, redo rarely works | binary search, half of 8 | 5% | – | – | 32 | 489 |
| one step, redo rarely works | test every step, 8 replays | 27% | – | – | 160 | 1680 |
| one step, redo rarely works | test every step, 8 replays, may say none | 4% | – | – | 160 | 1680 |
| one step, redo rarely works | screen, bisect, confirm | 12% | – | – | 100 | 1168 |
| one step, redo rarely works | Fathom | 29% | 2% | 0.4% | 77 | 671 |
| one step, later luck saves 1 in 5 | binary search, any success of 8 | 6% | – | – | 38 | 217 |
| one step, later luck saves 1 in 5 | binary search, half of 8 | 89% | – | – | 35 | 363 |
| one step, later luck saves 1 in 5 | test every step, 8 replays | 97% | – | – | 160 | 1680 |
| one step, later luck saves 1 in 5 | test every step, 8 replays, may say none | 92% | – | – | 160 | 1680 |
| one step, later luck saves 1 in 5 | screen, bisect, confirm | 99% | – | – | 149 | 1428 |
| one step, later luck saves 1 in 5 | Fathom | 98% | 98% | 0.0% | 49 | 444 |
| three steps share the damage | binary search, any success of 8 | 87% | – | – | 35 | 253 |
| three steps share the damage | binary search, half of 8 | 56% | – | – | 35 | 364 |
| three steps share the damage | test every step, 8 replays | 74% | – | – | 160 | 1680 |
| three steps share the damage | test every step, 8 replays, may say none | 40% | – | – | 160 | 1680 |
| three steps share the damage | screen, bisect, confirm | 81% | – | – | 174 | 1911 |
| three steps share the damage | Fathom | 82% | 32% | 0.2% | 94 | 620 |
| no step, always fails again | binary search, any success of 8 | 0% | – | – | 32 | 496 |
| no step, always fails again | binary search, half of 8 | 0% | – | – | 32 | 496 |
| no step, always fails again | test every step, 8 replays | 0% | – | – | 160 | 1680 |
| no step, always fails again | test every step, 8 replays, may say none | 100% | – | – | 160 | 1680 |
| no step, always fails again | screen, bisect, confirm | 100% | – | – | 56 | 616 |
| no step, always fails again | Fathom | 100% | 0% | 0.0% | 10 | 153 |
