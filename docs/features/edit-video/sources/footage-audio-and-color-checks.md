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
- ffmpeg's AAC brings single peaks back after the limiter, in a few points that
  change with a 0.1 dB difference in the input. The whole edit, limited to
  −2.5 dBFS, came out with a highest sample of +1.8 dBFS at 192 kb/s and of
  +1.2 at 256 kb/s; with noise substitution off (`-aac_pns 0`) −1.2 and −1.4,
  but −0.2 at 256 kb/s when the audio started 700 samples later. With intensity
  stereo and temporal noise shaping off too, at 256 kb/s, it stayed between
  −1.8 and −1.5 on five versions of the edit (three starting points, 0.1 dB up
  and down). The quick coder (`-aac_coder fast`) reached +0.1.
- The whole edit of 41 minutes, encoded that way: −14.2 LUFS, peak −1.4 dBTP,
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
