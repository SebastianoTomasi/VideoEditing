# Footage: audio and color checks

Measurements behind the values in
[The footage scripts](../implementation/edit-pipeline-mechanics.md#the-footage-scripts),
made on 18 December 2026 on the clips of the first outing (GoPro 4K at 120 fps,
iPhone 1080p HLG) with ffmpeg 8.0.1. The clips are not in git, so the numbers
cannot be repeated from the repository.

## Loudness and peaks

- The clips of one outing went from −40 to −14 LUFS. The limits of −8 and
  +13 dB toward −20 LUFS are those its final edit was rendered with; no other
  limits were compared.
- loudnorm in one pass, then the limiter, left four stretches of 200 s between
  −14.3 and −16.8 LUFS. Raising the gain before the limiter by what was
  missing, measured again each time, brought them to −14.2, −14.5, −14.5, and
  −14.0 in three steps. A measurement takes about 18 s for 41 minutes, loudnorm
  about 150 s.
- Peaks of one stretch of 240 s: −2.5 dBTP after the limiter, +1.7 after
  ffmpeg's AAC at 192 kb/s, −1.8 at 256 kb/s, −1.9 at 320 kb/s.
- The whole edit of 41 minutes, at 256 kb/s: −14.2 LUFS, peak −0.5 dBTP,
  loudness range 8.2 LU. Normalizing it took 3 minutes.

## Color range

- ffprobe gives the GoPro clips as `yuvj420p`, `pc` (full range), and the
  iPhone clips as `yuv420p10le`, `tv`, `bt2020nc`, `arib-std-b67`.
- Rendered to TV range, the average luma of a GoPro frame went from 110.8 to
  111.7, against the 111.1 the conversion predicts.

## HLG to SDR

Two conversions compared on 18 iPhone clips, three frames each, by eye and by
numbers: `tonemap=hable` after a linear conversion at 203 nits, and the HLG
curve kept as it is with only the primaries converted to bt709.

- A face filmed close up, indoors: red with hable, natural with the curve kept.
- In the cave and in the dark (15 clips, one of them black): nearly the same
  image, about 30 % brighter with the curve kept.
- Outdoors by day (2 clips): the curve kept gives a brighter and paler image,
  hable a darker and more saturated one. At most 1.6 % of the pixels reach
  white, none with hable.
