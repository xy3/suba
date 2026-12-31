# Timing cases

Written by `bench/timing.py`. Right means at least 95% of the lines are within 0.5 s. For another film's subtitles, refusing is the right answer.

| Kind | Cases | Right | Wrong, but saved | Refused |
|---|---:|---:|---:|---:|
| Shift | 5 | 5 | 0 | 0 |
| PAL speed | 5 | 5 | 0 | 0 |
| Drifts or wanders, no cut | 10 | 7 | 3 | 0 |
| 24 against 23.976 fps | 10 | 10 | 0 | 0 |
| Two cuts, jumps under 15 s | 32 | 15 | 17 | 0 |
| Two cuts, jumps of 25 s or more | 24 | 13 | 5 | 6 |
| Sound starts late | 6 | 6 | 0 | 0 |
| Another film's subtitles | 4 | — | 0 | 4 |

| Case | Result | Lines right | Worst line | Cuts found |
|---|---|---:|---:|---:|
| Tears of Steel, en: +7.3 s | right | 100% | 0.1 s | 0 |
| Tears of Steel, en: PAL, +1 s | right | 100% | 0.1 s | 0 |
| Tears of Steel, en: +5 s, drifts 0.9 s by the end | right | 100% | 0.2 s | 0 |
| Tears of Steel, en: +5 s, wanders 0.8 s either way | wrong | 62% | 0.8 s | 0 |
| Tears of Steel, en: 24 fps subtitles, 23.976 fps film | right | 100% | 0.1 s | 0 |
| Tears of Steel, en: 23.976 fps subtitles, 24 fps film | right | 100% | 0.1 s | 0 |
| Tears of Steel, en: +5 s, then +12 s at 35%, +20 s at 65% | wrong | 70% | 7.9 s | 1 |
| Tears of Steel, en: +5 s, then -4 s at 35%, +5 s at 65% | wrong | 75% | 8.9 s | 0 |
| Tears of Steel, en: +3 s, then +12 s at 35%, +24 s at 65% | wrong | 22% | 8.2 s | 0 |
| Tears of Steel, en: +20 s, then +14 s at 35%, +6 s at 65% | wrong | 70% | 14.2 s | 1 |
| Tears of Steel, en: +5 s, then +30 s at 35%, +60 s at 65% | refused | — | — | — |
| Tears of Steel, en: +60 s, then +35 s at 35%, +5 s at 65% | refused | — | — | — |
| Tears of Steel, en: +5 s, then +45 s at 35%, +10 s at 65% | refused | — | — | — |
| Tears of Steel, en: sound starts 14.1 s in, in sync, --jobs 1 | right | 100% | 0.1 s | 0 |
| Tears of Steel, en: sound starts 14.1 s in, in sync, --jobs 2 | right | 100% | 0.1 s | 0 |
| Tears of Steel, en: sound starts 14.1 s in, in sync, --jobs 4 | right | 100% | 0.1 s | 0 |
| Tears of Steel, de: +7.3 s | right | 100% | 0.1 s | 0 |
| Tears of Steel, de: PAL, +1 s | right | 100% | 0.1 s | 0 |
| Tears of Steel, de: +5 s, drifts 0.9 s by the end | right | 100% | 0.2 s | 0 |
| Tears of Steel, de: +5 s, wanders 0.8 s either way | wrong | 62% | 0.8 s | 0 |
| Tears of Steel, de: 24 fps subtitles, 23.976 fps film | right | 100% | 0.1 s | 0 |
| Tears of Steel, de: 23.976 fps subtitles, 24 fps film | right | 100% | 0.1 s | 0 |
| Tears of Steel, de: +5 s, then +12 s at 35%, +20 s at 65% | wrong | 70% | 7.9 s | 1 |
| Tears of Steel, de: +5 s, then -4 s at 35%, +5 s at 65% | wrong | 75% | 8.9 s | 0 |
| Tears of Steel, de: +3 s, then +12 s at 35%, +24 s at 65% | wrong | 22% | 8.2 s | 0 |
| Tears of Steel, de: +20 s, then +14 s at 35%, +6 s at 65% | wrong | 70% | 14.2 s | 1 |
| Tears of Steel, de: +5 s, then +30 s at 35%, +60 s at 65% | refused | — | — | — |
| Tears of Steel, de: +60 s, then +35 s at 35%, +5 s at 65% | refused | — | — | — |
| Tears of Steel, de: +5 s, then +45 s at 35%, +10 s at 65% | refused | — | — | — |
| Charade, en: +7.3 s | right | 100% | 0.3 s | 0 |
| Charade, en: PAL, +1 s | right | 100% | 0.3 s | 0 |
| Charade, en: +5 s, drifts 0.9 s by the end | right | 100% | 0.3 s | 0 |
| Charade, en: +5 s, wanders 0.8 s either way | right | 100% | 0.4 s | 0 |
| Charade, en: 24 fps subtitles, 23.976 fps film | right | 100% | 0.3 s | 0 |
| Charade, en: 23.976 fps subtitles, 24 fps film | right | 100% | 0.3 s | 0 |
| Charade, en: +5 s, then +12 s at 35%, +20 s at 65% | right | 99% | 7.2 s | 2 |
| Charade, en: +5 s, then +12 s at 45%, +20 s at 60% | right | 100% | 0.4 s | 2 |
| Charade, en: +5 s, then -4 s at 35%, +5 s at 65% | right | 100% | 8.8 s | 2 |
| Charade, en: +5 s, then -4 s at 45%, +5 s at 60% | wrong | 85% | 8.7 s | 0 |
| Charade, en: +3 s, then +12 s at 35%, +24 s at 65% | right | 99% | 9.2 s | 2 |
| Charade, en: +3 s, then +12 s at 45%, +24 s at 60% | right | 100% | 0.4 s | 2 |
| Charade, en: +20 s, then +14 s at 35%, +6 s at 65% | right | 99% | 7.7 s | 2 |
| Charade, en: +20 s, then +14 s at 45%, +6 s at 60% | wrong | 85% | 8.3 s | 1 |
| Charade, en: +5 s, then +30 s at 35%, +60 s at 65% | right | 100% | 0.3 s | 2 |
| Charade, en: +5 s, then +30 s at 45%, +60 s at 60% | right | 100% | 0.4 s | 2 |
| Charade, en: +60 s, then +35 s at 35%, +5 s at 65% | right | 99% | 30.3 s | 2 |
| Charade, en: +60 s, then +35 s at 45%, +5 s at 60% | wrong | 85% | 30.3 s | 1 |
| Charade, en: +5 s, then +45 s at 35%, +10 s at 65% | right | 99% | 35.3 s | 2 |
| Charade, en: +5 s, then +45 s at 45%, +10 s at 60% | right | 99% | 35.3 s | 2 |
| Charade, en: sound starts 14.1 s in, in sync, --jobs 1 | right | 100% | 0.3 s | 0 |
| Charade, en: sound starts 14.1 s in, in sync, --jobs 2 | right | 100% | 0.3 s | 0 |
| Charade, en: sound starts 14.1 s in, in sync, --jobs 4 | right | 100% | 0.3 s | 0 |
| Charade, fr: +7.3 s | right | 100% | 0.1 s | 0 |
| Charade, fr: PAL, +1 s | right | 100% | 0.1 s | 0 |
| Charade, fr: +5 s, drifts 0.9 s by the end | right | 100% | 0.1 s | 0 |
| Charade, fr: +5 s, wanders 0.8 s either way | right | 100% | 0.3 s | 0 |
| Charade, fr: 24 fps subtitles, 23.976 fps film | right | 100% | 0.1 s | 0 |
| Charade, fr: 23.976 fps subtitles, 24 fps film | right | 100% | 0.1 s | 0 |
| Charade, fr: +5 s, then +12 s at 35%, +20 s at 65% | right | 99% | 7.9 s | 2 |
| Charade, fr: +5 s, then +12 s at 45%, +20 s at 60% | right | 100% | 0.3 s | 2 |
| Charade, fr: +5 s, then -4 s at 35%, +5 s at 65% | right | 99% | 9.1 s | 2 |
| Charade, fr: +5 s, then -4 s at 45%, +5 s at 60% | wrong | 85% | 9.1 s | 0 |
| Charade, fr: +3 s, then +12 s at 35%, +24 s at 65% | right | 99% | 8.9 s | 2 |
| Charade, fr: +3 s, then +12 s at 45%, +24 s at 60% | right | 100% | 0.3 s | 2 |
| Charade, fr: +20 s, then +14 s at 35%, +6 s at 65% | right | 99% | 6.1 s | 2 |
| Charade, fr: +20 s, then +14 s at 45%, +6 s at 60% | wrong | 85% | 7.9 s | 1 |
| Charade, fr: +5 s, then +30 s at 35%, +60 s at 65% | right | 100% | 0.1 s | 2 |
| Charade, fr: +5 s, then +30 s at 45%, +60 s at 60% | right | 100% | 0.3 s | 2 |
| Charade, fr: +60 s, then +35 s at 35%, +5 s at 65% | right | 100% | 29.9 s | 2 |
| Charade, fr: +60 s, then +35 s at 45%, +5 s at 60% | wrong | 85% | 29.9 s | 1 |
| Charade, fr: +5 s, then +45 s at 35%, +10 s at 65% | right | 100% | 35.1 s | 2 |
| Charade, fr: +5 s, then +45 s at 45%, +10 s at 60% | wrong | 63% | 38.5 s | 0 |
| Sita, pt: +7.3 s | right | 100% | 0.1 s | 0 |
| Sita, pt: PAL, +1 s | right | 100% | 0.0 s | 0 |
| Sita, pt: +5 s, drifts 0.9 s by the end | right | 96% | 0.6 s | 0 |
| Sita, pt: +5 s, wanders 0.8 s either way | wrong | 51% | 2.4 s | 0 |
| Sita, pt: 24 fps subtitles, 23.976 fps film | right | 100% | 0.0 s | 0 |
| Sita, pt: 23.976 fps subtitles, 24 fps film | right | 100% | 0.0 s | 0 |
| Sita, pt: +5 s, then +12 s at 35%, +20 s at 65% | right | 99% | 8.2 s | 2 |
| Sita, pt: +5 s, then +12 s at 45%, +20 s at 60% | wrong | 80% | — | 1 |
| Sita, pt: +5 s, then -4 s at 35%, +5 s at 65% | wrong | 95% | 9.2 s | 2 |
| Sita, pt: +5 s, then -4 s at 45%, +5 s at 60% | wrong | 85% | 9.0 s | 0 |
| Sita, pt: +3 s, then +12 s at 35%, +24 s at 65% | right | 99% | 12.2 s | 2 |
| Sita, pt: +3 s, then +12 s at 45%, +24 s at 60% | wrong | 92% | 12.1 s | 2 |
| Sita, pt: +20 s, then +14 s at 35%, +6 s at 65% | right | 96% | 7.7 s | 2 |
| Sita, pt: +20 s, then +14 s at 45%, +6 s at 60% | wrong | 85% | 7.8 s | 1 |
| Sita, pt: +5 s, then +30 s at 35%, +60 s at 65% | right | 95% | — | 2 |
| Sita, pt: +5 s, then +30 s at 45%, +60 s at 60% | wrong | 93% | — | 2 |
| Sita, pt: +60 s, then +35 s at 35%, +5 s at 65% | wrong | 95% | 29.8 s | 2 |
| Sita, pt: +60 s, then +35 s at 45%, +5 s at 60% | right | 96% | 30.1 s | 2 |
| Sita, pt: +5 s, then +45 s at 35%, +10 s at 65% | right | 97% | 34.8 s | 2 |
| Sita, pt: +5 s, then +45 s at 45%, +10 s at 60% | right | 97% | 39.9 s | 2 |
| Night of the Living Dead's on Charade | refused | — | — | — |
| Night of the Living Dead's on Sita | refused | — | — | — |
| Charade's on Sita | refused | — | — | — |
| Sita's on Charade | refused | — | — | — |
