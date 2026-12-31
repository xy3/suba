# Real subtitles from OpenSubtitles

49 subtitles people uploaded for Charade, Tears of Steel and Sita Sings the Blues, run through each tool against our copy of the film and checked line by line against the official track.  How they were chosen and scored: `bench/real.py`.

| | suba | ffsubsync | alass | lapse |
|---|---|---|---|---|
| Off by one offset (18) | 18 fixed, 98.8% of lines | 17 fixed, 97.9% of lines | 17 fixed, 97.3% of lines | 17 fixed, 97.6% of lines |
| Drifts or uneven: no single offset fits (8) | 1 fixed, 94.3% of lines | 0 fixed, 68.4% of lines | 0 fixed, 75.5% of lines | 0 fixed, 90.7% of lines |
| Already in sync (23) | 23 kept, 99.6% of lines | 22 kept, 99.4% of lines | 8 kept, 34.9% of lines | 22 kept, 99.4% of lines |
| Median time, Charade | 10 s | 64 s | 59 s | 8 s |

A file counts as fixed when a tool lands its checked lines within 0.5 s as well as the file's own timing allows, less two points; a file already in sync counts as kept when it stays that way.  The share of lines is the mean over the group's files, for the files each tool wrote.

The tools were timed on different days here.  `bench/speed.py` runs suba and lapse in turn on the same Charade files: median 8 s for suba 0.8.5, 11 s for lapse.

## Off by one offset

| File | Release | Lines checked | Best possible | suba | ffsubsync | alass | lapse |
|---|---|---|---|---|---|---|---|
| [en-11524334.srt](https://www.opensubtitles.com/en/subtitles/10620446) | Charade 1963 1080p CRiTERiON BluRay x264 BARC0DE | 1267 of 1452 | 99.8% | 99.4% | 99.2% | 99.1% | 99.4% |
| [en-9650126.srt](https://www.opensubtitles.com/en/subtitles/8728832) | Charade.1963.criterion.dvdrip | 1243 of 1517 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| [en-7018958.srt](https://www.opensubtitles.com/en/subtitles/6064487) | Universal Blu-ray | 1053 of 1536 | 98.1% | 97.7% | 97.7% | 97.8% | 97.8% |
| [fr-6689932.srt](https://www.opensubtitles.com/en/subtitles/5656187) | Charade (1963) 2398ok | 1278 of 1362 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| [en-718618.srt](https://www.opensubtitles.com/en/subtitles/650559) | Charade_1963 | 1048 of 1503 | 98.3% | 97.9% | 81.6% | 70.8% | 76.0% |
| [pt-BR-718602.srt](https://www.opensubtitles.com/en/subtitles/650492) | Charade.1963.1080p.BluRay.x264-CiNEFiLE | 1377 of 1480 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| [en-718422.srt](https://www.opensubtitles.com/en/subtitles/650378) | Charade.1963.Criterion.Collection.1080p.BluRay.x | 1108 of 1398 | 97.9% | 97.8% | 97.8% | 97.9% | 97.7% |
| [en-717751.srt](https://www.opensubtitles.com/en/subtitles/649810) | Charade (1963) 23.976 ftp must 2 sec foewarded f | 1067 of 1493 | 98.2% | 97.9% | 97.9% | 98.0% | 97.9% |
| [en-717705.srt](https://www.opensubtitles.com/en/subtitles/649759) | charade.1963.criterion.dvdrip.x264-NoGrp | 1048 of 1503 | 98.3% | 97.9% | 97.9% | 97.9% | 97.9% |
| [fr-716681.srt](https://www.opensubtitles.com/en/subtitles/648756) | Charade.1963.560x304.24fps.771kbs.96mp3.MultiSub | 1278 of 1362 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| [en-716400.srt](https://www.opensubtitles.com/en/subtitles/648558) | Charade.1963.1080p.BluRay.x264-CiNEFiLE | 1067 of 1493 | 98.2% | 97.9% | 97.9% | 98.0% | 97.9% |
| [en-716276.srt](https://www.opensubtitles.com/en/subtitles/648417) | Charade.1963.BRRip.H264.AAC.Gopo | 1106 of 1404 | 98.1% | 98.0% | 98.0% | 97.9% | 97.9% |
| [en-716182.srt](https://www.opensubtitles.com/en/subtitles/648317) | Charade.1963.720p.BluRay.x264-CiNEFiLE | 1064 of 1405 | 98.0% | 97.9% | 97.9% | 98.0% | 97.8% |
| [en-716142.srt](https://www.opensubtitles.com/en/subtitles/648290) | Charade.1963.720p.BluRay.x264-CiNEFiLE | 1018 of 1493 | 98.1% | 97.8% | 97.8% | 97.9% | 97.8% |
| [fr-715787.srt](https://www.opensubtitles.com/en/subtitles/647979) | Charade.1963.720p.BluRay.x264-CiNEFiLE | 960 of 1383 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| [en-715765.srt](https://www.opensubtitles.com/en/subtitles/647959) | Charade.1963.CRiTERiON.720p.BluRay.x264-CiNEFiLE | 1106 of 1404 | 98.1% | 98.0% | 98.0% | 97.9% | 97.9% |
| [en-715760.srt](https://www.opensubtitles.com/en/subtitles/647900) | Charade.1963.560x304.24fps.771kbs.96mp3.MultiSub | 1243 of 1517 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| [pt-BR-715467.srt](https://www.opensubtitles.com/en/subtitles/647687) | Charade.1963.560x304.24fps.771kbs.96mp3.MultiSub | 1379 of 1482 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |

## Drifts or uneven: no single offset fits

| File | Release | Lines checked | Best possible | suba | ffsubsync | alass | lapse |
|---|---|---|---|---|---|---|---|
| [fr-6688352.srt](https://www.opensubtitles.com/en/subtitles/5654386) | Charade_1963_1080p_FR_EN_X264_AAC | 960 of 1383 | 100.0% | 100.0% | 59.8% | 76.7% | 95.1% |
| [pt-BR-718189.srt](https://www.opensubtitles.com/en/subtitles/650160) | Charade.1963.Criterion.Collection.1080p.BluRay.x | 1330 of 1487 | 99.3% | 95.6% | 76.2% | 82.0% | 89.0% |
| [pt-BR-717715.srt](https://www.opensubtitles.com/en/subtitles/649774) | Charade (1963)[DVDRip][big_dad_e] | 1373 of 1488 | 99.3% | 95.7% | 77.6% | 91.4% | 93.9% |
| [pt-BR-715871.srt](https://www.opensubtitles.com/en/subtitles/648038) | Charade.1963.560x304.24fps.771kbs.96mp3.MultiSub | 1373 of 1487 | 99.4% | 95.6% | 80.2% | 91.8% | 89.1% |
| [pt-BR-715629.srt](https://www.opensubtitles.com/en/subtitles/647827) | Charade.1963.560x304.24fps.771kbs.96mp3.MultiSub | 1373 of 1488 | 99.4% | 96.1% | 80.2% | 91.8% | 89.1% |
| [pt-BR-714990.srt](https://www.opensubtitles.com/en/subtitles/647244) | Charade (1963) 700,31MB | 1373 of 1488 | 99.3% | 96.1% | 88.1% | 90.0% | 85.9% |
| [pt-PT-714816.srt](https://www.opensubtitles.com/en/subtitles/647085) | Charade (1963) | 1378 of 1490 | 99.4% | refused | 42.1% | 0.7% | refused |
| [pt-PT-714802.srt](https://www.opensubtitles.com/en/subtitles/647075) | Charade (1963) | 1365 of 1489 | 99.4% | 81.2% | 42.9% | 79.3% | 92.6% |

## Already in sync

| File | Release | Lines checked | Best possible | suba | ffsubsync | alass | lapse |
|---|---|---|---|---|---|---|---|
| [en-716374.srt](https://www.opensubtitles.com/en/subtitles/648536) | Charade (1963) | 1106 of 1404 | 98.1% | 98.0% | 98.0% | 97.9% | 97.9% |
| [pt-BR-715433.srt](https://www.opensubtitles.com/en/subtitles/647650) | Charade.(1963).DVDRip.DivX-Namron.avi | 1379 of 1482 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| [fr-714986.srt](https://www.opensubtitles.com/en/subtitles/647229) | Charade | 1278 of 1364 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| [fr-714776.srt](https://www.opensubtitles.com/en/subtitles/647049) | Charade.1963.DVDRip.DivX | 929 of 1384 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| [en-714796.srt](https://www.opensubtitles.com/en/subtitles/647067) | Charade (1963) | 1310 of 1428 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| [fr-714848.srt](https://www.opensubtitles.com/en/subtitles/647116) | Charade (1963) | 960 of 1384 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| [en-714834.srt](https://www.opensubtitles.com/en/subtitles/647104) | Charade (1963) DVDRip (SiRiUs sHaRe) | 1243 of 1517 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| [en-714822.srt](https://www.opensubtitles.com/en/subtitles/647091) | Charade (1963) | 1297 of 1516 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| [en-12012862.srt](https://www.opensubtitles.com/en/subtitles/11116784) | Tears of Steel (2012) | 39 of 81 | 92.3% | 92.3% | 87.2% | 2.6% | 87.2% |
| [nl-917790.srt](https://www.opensubtitles.com/en/subtitles/838432) | Tears Of Steel (2012) 1080p | 61 of 76 | 100.0% | 100.0% | 100.0% | 0.0% | 100.0% |
| [ja-917774.srt](https://www.opensubtitles.com/en/subtitles/838419) | Tears Of Steel (2012) 1080p | 44 of 76 | 100.0% | 100.0% | 100.0% | 0.0% | 100.0% |
| [de-917750.srt](https://www.opensubtitles.com/en/subtitles/838394) | Tears Of Steel (2012) 1080p | 58 of 77 | 100.0% | 100.0% | 100.0% | 1.7% | 100.0% |
| [ru-917763.srt](https://www.opensubtitles.com/en/subtitles/838409) | Tears Of Steel (2012) 1080p | 58 of 76 | 100.0% | 100.0% | 100.0% | 0.0% | 100.0% |
| [fr-917727.srt](https://www.opensubtitles.com/en/subtitles/838373) | Tears Of Steel (2012) 1080p | 60 of 76 | 100.0% | 100.0% | 100.0% | 0.0% | 100.0% |
| [es-917739.srt](https://www.opensubtitles.com/en/subtitles/838382) | Tears Of Steel (2012) 1080p | 61 of 76 | 100.0% | 100.0% | 100.0% | 0.0% | 100.0% |
| [en-917711.srt](https://www.opensubtitles.com/en/subtitles/838359) | Tears Of Steel (2012) 1080p | 59 of 76 | 100.0% | 100.0% | 100.0% | 0.0% | 100.0% |
| [en-917635.srt](https://www.opensubtitles.com/en/subtitles/838284) | Tears.of.Steel.2012.4K.[3840x1714].x264.anoXmous | 61 of 76 | 100.0% | 100.0% | 100.0% | 0.0% | 100.0% |
| [it-917443.srt](https://www.opensubtitles.com/en/subtitles/838098) | TOS | 61 of 76 | 100.0% | 100.0% | 100.0% | 0.0% | 100.0% |
| [es-917388.srt](https://www.opensubtitles.com/en/subtitles/838039) | TOS | 62 of 76 | 100.0% | 100.0% | 100.0% | 0.0% | 100.0% |
| [de-917369.srt](https://www.opensubtitles.com/en/subtitles/838025) | TOS | 61 of 76 | 100.0% | 100.0% | 100.0% | 0.0% | 100.0% |
| [en-917137.srt](https://www.opensubtitles.com/en/subtitles/837817) | Tears of Steel (2012) | 56 of 71 | 100.0% | 100.0% | 100.0% | 0.0% | 100.0% |
| [ru-917081.srt](https://www.opensubtitles.com/en/subtitles/837755) | Tears of steel | 58 of 76 | 100.0% | 100.0% | 100.0% | 0.0% | 100.0% |
| [pt-BR-4371720.srt](https://www.opensubtitles.com/en/subtitles/4282877) | Sita sings the Blues | 580 of 686 | 100.0% | 100.0% | 100.0% | 1.4% | 100.0% |
