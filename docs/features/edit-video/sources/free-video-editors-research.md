# Free video editors for a project the agent writes and reads

Research of 16 December 2026, for the footage of an outing: which free video
editor on Windows with an NVIDIA GPU lets the agent write a project (clips on
a timeline, in and out points, a rotation override per clip, text), the user
refine it by hand, and the agent read back the saved project, ideally also
rendering it from the command line. The material was 63 GoPro HERO10 clips
(4K, 119.88 fps, HEVC 8-bit) and 17 iPhone clips (1080p, HEVC 10-bit HLG,
some with a wrong rotation flag).

Where it looked: the official documentation, release notes, forums and bug
trackers of each editor, GitHub release pages, download.kde.org, and the
winget catalog (a read-only `winget search`). Numbers in brackets are the URLs
at the end. **(U)** marks what no primary source confirmed.

## Comparison

| Editor | Version, winget id | Project the agent writes and reads | Command-line render | HEVC 4K 120 fps | iPhone HLG | Rotation override |
|---|---|---|---|---|---|---|
| **Shotcut** | 26.11.15 (16 Nov 2026), `Meltytech.Shotcut`, 143 MB | MLT XML, documented [1]; Shotcut's own tags documented too, "subject to change" [2]. In and out points may be frames, SMPTE timecode, or clock time [3]. No OTIO, FCPXML, or EDL import found (U) | `melt.exe` in the install folder [4][5] | Hardware decoding through Media Foundation, on by default on Windows, only with preview scaling or sources up to 1080p60; proxies still advised [6]. Reads proxy folders in the Resolve and Premiere layout since 26.11 [9] | HLG and PQ project modes since 26.6 [7]; HLG to SDR only through a manual conversion users find weak [10] | Properties > Rotation [11]; MLT's `rotate` takes multiples of 90° [12] |
| **Kdenlive** | 26.12.0 (15 Dec 2026), `KDE.Kdenlive`, 131 MB | A superset of MLT XML with `kdenlive:uuid` sequences [16]; a maintainer calls it "not a defined interface" with "no promise to remain stable" [17]. OTIO import and export, without effects [18] | `melt.exe` shipped [22]; `kdenlive --render` on an MLT script [20]; `--render-preset` on a project opens the GUI (open bug) [21] | Hardware decoding option since 25.08 [24]; GPU decoding for playback still planned, per a user in Dec 2026 [25] | Not found (U) | "Force rotate" in 90° steps, stored as MLT `rotate` [23] |
| **DaVinci Resolve, free** | 21.1 (8 Sep 2026), not in winget | A project database, not a text file (U). Imports OTIO, FCPXML, EDL, AAF [32] | None: 21.1 "moved the ability to script in Python to the Studio version" [28]; the MCP integration is Studio-only [29] | Decodes 8- and 10-bit HEVC through Windows; GPU acceleration is Studio-only [30][31] | HDR tools Studio-only [28] | (U) |
| **OpenShot** | 4.3.0 (Dec 2026), `OpenShot.OpenShot`, 250 MB | `.osp`, JSON (U); imports CMX3600 EDL and FCP7 XML, not OTIO or FCPXML [35] | Experimental `openshot-cli` since 4.1; rendering a saved project not documented [33] | 720p copies with "Auto-Optimize" [33]; hardware decoding depends on build and driver [34] | Tone mapping improved in 4.3 [34] | Rotation keyframes, a transform rather than a flag [35] |
| **Olive** | 0.1.0 (`OliveTeam.OliveVideoEditor`) | README: "alpha software… highly unstable"; last commit Dec 2024 [36] | – | – | – | – |
| **LosslessCut** | 3.70.2 (28 Oct 2026), `ch.LosslessCut`, 152 MB | One `.llc` of segments per media file, not a timeline; imports CSV, EDL, FCPXML, OTIO segments [37] | The CLI drives a running GUI [38] | Chromium's hardware decoder [39] | – | Lossless change of the rotation flag [37]; cuts at keyframes only |

## Conclusion of the research

Shotcut 26.11: a documented text project the agent writes and reads back,
`melt.exe` to render or check it from the command line, and rotation as one
property per clip. Second choice Kdenlive through OTIO, which carries neither
rotation nor text. Resolve's free edition is ruled out: no text project, no
scripting since 21.1, no GPU decoding of HEVC.

Risks of Shotcut found:

1. Its own tags may change [2]: write a minimal project and test each upgrade.
2. An SDR project does not tone-map HLG clips well [10]: convert them to SDR
   before building the project.
3. Regressions between releases: the hardware scaler broke in 26.4 and was
   fixed in 26.6 [7]; a hardware-decoding crash appeared in 26.9 and was fixed
   in 26.11 [9]; proxies dropped rotation until 26.8.1 [8].
4. Hardware decoding covers only preview scaling, so smooth 4K 120 fps
   scrubbing still needs light copies [6]; MLT 7.34 and later turn it off for
   clips with a rotation flag [13].
5. After a 25.12 upgrade, leftover Qt 5 files broke `melt` until a clean
   reinstall [4].

## Checked on the first outing (17 December 2026)

With Shotcut 26.11.15 and its `melt` 7.43.0, on the clips of the first outing:

- Shotcut opened a project written by the agent, and the user cut in it:
  clips as `avformat-novalidate` chains, a `main_bin` playlist with every
  clip, and track V1.
- `melt` rendered a project with a timewarp producer for each changed speed
  (`<speed>:<path>`, `warp_speed`, `warp_resource`), every piece at the
  expected second of its clip, sped-up and slowed-down pieces included. That
  Shotcut opens such a producer, and that it writes a speed change the same
  way, is not yet checked.
- A project saved by Shotcut writes in and out points as clock time
  (`00:00:10.477`), and a transition as a `tractor` with two tracks, used as
  an entry of the track.
- Shotcut keeps unsaved changes in
  `%LOCALAPPDATA%\Meltytech\Shotcut\autosave\<MD5 of the project path>.mlt`,
  the path written with forward slashes. Observed, not documented.
- The window title of an open project ends with the tail of its path, as
  `tasklist /V` shows it.
- 720p working copies made with ffmpeg on NVENC: decoding and scaling a GoPro
  clip on the GPU ran at about 6 times real time, against about 2 when the
  frames came down to the CPU for scaling.

## Checked while cutting (18 December 2026)

On the same outing, cut in Shotcut by the user and rendered from the clips:

- When two pieces on V1 share a producer, removing one with X removes the
  other. With a producer for each piece it does not happen.
- Shotcut keeps a Mute filter as a `volume` filter with `shotcut:filter`
  `muteVolume` and `gain` 0, and a Gain / Volume filter as `volume` with
  `audioGain` and `level` in dB, both inside the clip's producer. It opened
  and saved a project with an audio track written by a script.
- `melt` plays a project with a muted piece and a sound on an audio track, as
  `riprese_shotcut.py crea` writes it, with the sound on the same samples as
  the edit and silence under it.
- Detach Audio turns off the clip's audio by setting its `astream` and
  `audio_index` to −1, and the picture of the copy on the audio track by
  setting `vstream` and `video_index` to −1
  ([source](https://github.com/mltframework/shotcut/blob/master/src/commands/timelinecommands.cpp),
  read, not tried).

## URLs

1. https://www.mltframework.org/docs/mltxml/
2. https://shotcut.org/notes/mltxml-annotations/
3. https://mltframework.org/blog/time_properties/
4. https://forum.shotcut.org/t/melt-issues-with-qt-6-seems-like-it/50866
5. https://forum.shotcut.org/t/command-line-rendering/4984
6. https://shotcut.org/blog/new-release-26.01.30/
7. https://www.shotcut.org/blog/new-release-26.6.25/
8. https://shotcut.org/blog/
9. https://www.shotcut.org/blog/new-release-26.11.15/
10. https://forum.shotcut.org/t/editing-hdr-source-clips/43385
11. https://forum.shotcut.org/pub/audio-video-properties
12. https://www.mltframework.org/plugins/ProducerAvformat/
13. https://bugs.kde.org/show_bug.cgi?id=510302
14. https://github.com/mltframework/shotcut/releases
15. https://github.com/microsoft/winget-pkgs/tree/master/manifests/m/Meltytech/Shotcut
16. https://invent.kde.org/multimedia/kdenlive/-/raw/master/dev-docs/fileformat.md
17. https://discuss.kde.org/t/issue-with-python-generated-kdenlive-project-won-t-open/30729
18. https://kdenlive.org/news/releases/25.04.0/
19. https://bugs.kde.org/show_bug.cgi?id=503692 (open OTIO issues; not read)
20. https://docs.kdenlive.org/en/exporting/render.html
21. https://bugs.kde.org/show_bug.cgi?id=495962
22. https://discuss.kde.org/t/running-melt-from-the-command-line-in-windows-batch-file/22705
23. https://invent.kde.org/multimedia/kdenlive/-/commit/bf6565da366b875e224a3989dcf98bcc664a9568
24. https://kdenlive.org/news/releases/25.08.0
25. https://discuss.kde.org/t/state-of-hardware-accelerated-gpu-features-in-kdenlive/49224
26. https://kdenlive.org/news/releases/26.12.0/
27. https://download.kde.org/stable/kdenlive/26.12/windows/
28. https://www.blackmagicdesign.com/us/support/content/readme/59dd4eef1f4941c29fb8dc48b33f5c87
29. https://www.cined.com/davinci-resolve-21-1-released-ai-assistant-integration-via-mcp-individual-hdr-trims-and-python-scripting-moves-to-studio/ (secondary)
30. https://documents.blackmagicdesign.com/SupportNotes/DaVinci_Resolve_21_Supported_Codec_List.pdf
31. https://forum.blackmagicdesign.com/viewtopic.php?p=1151572
32. https://www.steakunderwater.com/VFXPedia/__man/Resolve18-6/DaVinciResolve18_Manual_files/part1410.htm (manual mirror, secondary)
33. https://www.openshot.org/blog/2026/10/25/openshot-41-direct-text-editing-auto-optimize-command-line-editing/
34. https://www.openshot.org/blog/2026/12/04/openshot-4-3-vulkan-gpu-acceleration/
35. https://en.openshot.org/files/user-guide/import_export.html
36. https://github.com/olive-editor/olive
37. https://losslesscut.app/docs/features
38. https://losslesscut.app/docs/cli
39. https://github.com/mifi/lossless-cut

Not confirmed: Resolve's install size, project format, HLG tone mapping in
the free edition, and Lua scripting there; Kdenlive's HDR handling; that
OpenShot's `.osp` is JSON; that LosslessCut has no text overlays.
