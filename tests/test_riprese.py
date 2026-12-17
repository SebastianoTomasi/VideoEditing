import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import comune  # noqa: E402
from comune import UserError  # noqa: E402
from riprese_comune import (  # noqa: E402
    Clip, Segment, atempo, audio_filter, check_segments, clip_line, compact_transcript, edit_map,
    list_clips, parse_probe, parse_segments, segment_command, sentences_by_clip, video_filter,
)
from riprese_monta import render_plan  # noqa: E402
from riprese_prepara import frame_times, sheet_layout  # noqa: E402
from riprese_shotcut import (  # noqa: E402
    FPS, autosave, carry, clip_start, copy_command, copy_name, mlt_seconds, open_in_shotcut, project_xml,
    read_project,
)


def gopro(number="001", duration=30.0, start=0.0, **kw):
    values = dict(number=number, name=f"{number} GX01.MP4", duration=duration, width=3840, height=2160,
                  fps=119.88, transfer="bt709", rotation=0, audio_start=start)
    values.update(kw)
    return Clip(**values)


def iphone(number="002", duration=20.0, start=30.0):
    return Clip(number=number, name=f"{number} IMG.MOV", duration=duration, width=1920, height=1080,
                fps=30.0, transfer="arib-std-b67", rotation=0, audio_start=start)


class ProbeTests(unittest.TestCase):
    def probe(self, **video):
        stream = {"codec_type": "video", "width": 3840, "height": 2160, "r_frame_rate": "120000/1001",
                  "color_transfer": "bt709"}
        stream.update(video)
        return parse_probe(Path("023 GX013121.MP4"),
                           {"format": {"duration": "128.1"}, "streams": [stream, {"codec_type": "audio"}]})

    def test_number_fps_and_no_rotation(self):
        clip = self.probe()
        self.assertEqual((clip.number, clip.fps, clip.rotation, clip.hdr), ("023", 119.88, 0, False))

    def test_rotation_from_side_data(self):
        self.assertEqual(self.probe(side_data_list=[{"rotation": -90}]).rotation, -90)

    def test_hlg_is_hdr(self):
        self.assertTrue(self.probe(color_transfer="arib-std-b67").hdr)

    def test_without_audio_is_refused(self):
        with self.assertRaises(UserError):
            parse_probe(Path("a.mp4"), {"format": {"duration": "1"},
                                        "streams": [{"codec_type": "video", "width": 1, "height": 1}]})

    def test_line_flags_rotation_and_hdr(self):
        line = clip_line(gopro(rotation=-90))
        self.assertIn("verifica a occhio", line)
        self.assertIn("HDR", clip_line(iphone()))
        self.assertEqual(clip_line(gopro(duration=75)), "001  1:15  3840x2160 119.88 fps")


class ListClipsTests(unittest.TestCase):
    def test_sorted_and_numbers_must_be_unique(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name in ("002 b.MOV", "001 a.MP4", "note.md"):
                (folder / name).write_text("")
            self.assertEqual([p.name for p in list_clips(folder)], ["001 a.MP4", "002 b.MOV"])
            (folder / "002 c.MP4").write_text("")
            with self.assertRaises(UserError):
                list_clips(folder)


class TranscriptTests(unittest.TestCase):
    clips = [gopro("001", duration=10.0, start=0.0), gopro("002", duration=10.0, start=10.0)]

    def turns(self, *sentences):
        return [{"speaker": "Sebastiano Tomasi",
                 "segments": [{"start_sec": a, "end_sec": b, "text": t} for a, b, t in sentences]}]

    def test_times_become_clip_times(self):
        out = sentences_by_clip(self.turns((12.0, 13.5, "ciao")), self.clips)
        self.assertEqual((out[0].clip, out[0].start, out[0].end, out[0].continues), ("002", 2.0, 3.5, ""))

    def test_a_sentence_across_two_clips_stops_at_the_end_of_its_clip(self):
        out = sentences_by_clip(self.turns((8.0, 14.0, "siamo arrivati")), self.clips)
        self.assertEqual((out[0].clip, out[0].end, out[0].continues), ("001", 10.0, "002"))

    def test_unknown_voices_keep_their_number(self):
        turns = [{"speaker": "Persona 1", "segments": [{"start_sec": 1, "end_sec": 2, "text": "a"}]},
                 {"speaker": "Persona 2", "segments": [{"start_sec": 3, "end_sec": 4, "text": "b"}]}]
        text = compact_transcript(sentences_by_clip(turns, self.clips), self.clips)
        self.assertIn("Persona 1: a", text)
        self.assertIn("Persona 2: b", text)

    def test_compact_transcript_has_a_heading_per_clip(self):
        text = compact_transcript(sentences_by_clip(self.turns((8.0, 14.0, "su")), self.clips), self.clips)
        self.assertIn("## 001", text)
        self.assertIn("## 002", text)
        self.assertIn("- 8.0–10.0 Sebastiano: su  ↦ 002", text)


class SegmentTests(unittest.TestCase):
    clips = {"001": gopro("001", duration=30.0), "002": iphone("002", duration=20.0)}

    def test_list_and_object_forms(self):
        segments, unrotated = parse_segments([{"clip": "001", "da": 0, "a": 5}])
        self.assertEqual((segments[0].audio, unrotated), ("originale", set()))
        segments, unrotated = parse_segments({"senza_rotazione": ["023"],
                                              "segmenti": [{"clip": 1, "da": 0, "a": 8, "velocita": 4}]})
        self.assertEqual((segments[0].clip, segments[0].audio, unrotated), ("1", "ambiente", {"023"}))

    def test_unknown_key_is_refused(self):
        with self.assertRaises(UserError):
            parse_segments([{"clip": "001", "da": 0, "a": 5, "speed": 2}])

    def test_valid_segments_have_no_problems(self):
        segments = [Segment("001", 0, 5), Segment("001", 10, 12, speed=0.25, audio="ambiente"),
                    Segment("002", 0, 20)]
        self.assertEqual(check_segments(segments, self.clips), [])

    def test_problems(self):
        cases = {
            "va oltre": Segment("002", 15, 20.5),
            "non è in": Segment("009", 0, 1),
            "rallentare al massimo": Segment("002", 0, 2, speed=0.5, audio="ambiente"),
            "audio ambiente supera": Segment("001", 28, 29, speed=0.25, audio="ambiente"),
            "prima della fine": Segment("001", 5, 5),
            "luce": Segment("001", 0, 1, light=0.9),
        }
        for expected, segment in cases.items():
            with self.subTest(expected=expected):
                problems = check_segments([segment], self.clips)
                self.assertTrue(any(expected in p for p in problems), problems)

    def test_edit_map(self):
        mapped = edit_map([Segment("001", 0, 4), Segment("001", 10, 18, speed=4, audio="ambiente")])
        self.assertEqual([(m["inizio"], m["fine"]) for m in mapped], [(0.0, 4.0), (4.0, 6.0)])


class FilterTests(unittest.TestCase):
    def test_hdr_is_tonemapped_and_sdr_is_not(self):
        hdr = video_filter(Segment("002", 0, 5), iphone(), 1920, 1080, "f", "t")
        self.assertTrue(hdr.startswith("zscale=tin=arib-std-b67:"))
        self.assertIn("tonemap=hable", hdr)
        self.assertNotIn("tonemap", video_filter(Segment("001", 0, 5), gopro(), 1920, 1080, "f", "t"))

    def test_slow_motion_caption_title_and_fades(self):
        graph = video_filter(Segment("001", 0, 2, speed=0.25, caption="Sabato, 13:35",
                                     title="BUCO\nFrasassi", fade="entrambe", light=0.2),
                             gopro(), 3840, 2160, "f", "t")
        self.assertIn("setpts=(PTS-STARTPTS)/0.25", graph)
        self.assertIn("Sabato, 13\\:35", graph)
        self.assertEqual(graph.count("drawtext="), 3)
        self.assertIn("fade=t=out:st=7.20", graph)
        self.assertIn("eq=gamma=1.20", graph)

    def test_atempo_chains_outside_its_range(self):
        self.assertEqual(atempo(4), "atempo=2.0,atempo=2.0000")
        self.assertEqual(atempo(0.25), "atempo=0.5,atempo=0.5000")

    def test_audio_modes(self):
        self.assertTrue(audio_filter(Segment("001", 0, 4, speed=2)).startswith("[0:a]asetpts=PTS-STARTPTS,atempo=2.0000"))
        self.assertTrue(audio_filter(Segment("001", 0, 4, speed=2, audio="ambiente")).startswith("[1:a]"))
        self.assertTrue(audio_filter(Segment("001", 0, 4, audio="muto")).startswith("anullsrc"))
        self.assertIn("atrim=0:2.000", audio_filter(Segment("001", 0, 4, speed=2, audio="muto")))

    def test_command_skips_wrong_rotation_and_adds_ambient_input(self):
        quality = {"w": 1920, "h": 1080, "cq": 26, "codec": "h264_nvenc"}
        cmd = segment_command(Segment("023", 1, 3, speed=0.5, audio="ambiente"), gopro("023"),
                              Path("c.mp4"), True, quality, "f", "t", Path("o.mp4"))
        # -display_rotation 0, not -noautorotate, which leaves the flag in the output
        self.assertEqual(cmd[cmd.index("-display_rotation") + 1], "0")
        self.assertLess(cmd.index("-display_rotation"), cmd.index("-i"))
        self.assertNotIn("-noautorotate", cmd)
        self.assertEqual(cmd.count("-i"), 2)
        cmd = segment_command(Segment("001", 1, 3), gopro(), Path("c.mp4"), False, quality, "f", "t", Path("o.mp4"))
        self.assertNotIn("-display_rotation", cmd)
        self.assertEqual(cmd.count("-i"), 1)


class RenderPlanTests(unittest.TestCase):
    names = ["000.mp4", "001.mp4", "002.mp4"]

    def test_only_changed_or_missing_segments(self):
        redo, kept = render_plan(self.names, ["a", "B", "c"], {"000.mp4": "a", "001.mp4": "b", "002.mp4": "c"},
                                 [True, True, False], None)
        self.assertEqual(redo, [1, 2])
        self.assertEqual(kept, {"000.mp4": "a", "001.mp4": "B", "002.mp4": "c"})

    def test_solo_keeps_the_old_signature_of_what_it_skips(self):
        old = {"000.mp4": "a", "001.mp4": "b", "002.mp4": "c"}
        redo, kept = render_plan(self.names, ["A", "B", "c"], old, [True, True, True], {1})
        self.assertEqual(redo, [1])
        # 000 changed but was skipped: its old signature stays, so the next run renders it
        self.assertEqual(kept, {"000.mp4": "a", "001.mp4": "B", "002.mp4": "c"})


def shotcut_project(entries: str, extra: str = "", track: str = "") -> str:
    """A project as Shotcut 26.11 saves it: clock times, a main tractor last."""
    return f"""<?xml version="1.0" standalone="no"?>
<mlt LC_NUMERIC="C" version="7.43.0" producer="main_bin">
  <chain id="chain0" out="00:00:29.997">
    <property name="resource">C:\\video\\copie-shotcut\\001 2026-12-11 GX01.mp4</property>
    <property name="mlt_service">avformat-novalidate</property>
    <filter id="filter9"><property name="mlt_service">loudness_meter</property>
      <property name="shotcut:hidden">1</property></filter>
  </chain>
  <chain id="chain1" out="00:00:19.987">
    <property name="resource">C:/video/copie-shotcut/002 IMG.mp4</property>
    <property name="mlt_service">avformat-novalidate</property>
    <link id="link0"><property name="mlt_service">timeremap</property></link>
  </chain>
  <producer id="producer0" in="00:00:00.000" out="00:00:07.474">
    <property name="resource">4:C:/video/copie-shotcut/001 2026-12-11 GX01.mp4</property>
    <property name="mlt_service">timewarp</property>
    <property name="warp_speed">4</property>
    <property name="warp_resource">C:/video/copie-shotcut/001 2026-12-11 GX01.mp4</property>
  </producer>
  {extra}
  <playlist id="background"><entry producer="black" in="00:00:00.000" out="00:00:10.000"/></playlist>
  <playlist id="playlist0">
    <property name="shotcut:video">1</property>
    <property name="shotcut:name">V1</property>
{entries}
  </playlist>
  <playlist id="playlist1">
    <property name="shotcut:audio">1</property>
    <property name="shotcut:name">A1</property>
    {track}
  </playlist>
  <tractor id="tractor1" title="Shotcut version 26.11.15" in="00:00:00.000" out="00:00:10.000">
    <property name="shotcut">1</property>
    <track producer="background"/>
    <track producer="playlist0"/>
    <track producer="playlist1" hide="video"/>
  </tractor>
</mlt>
"""


class ShotcutTests(unittest.TestCase):
    clips = {"001": gopro("001"), "002": iphone("002")}

    def test_copy_name_and_time_of_day(self):
        self.assertEqual(copy_name(gopro(name="017 2026-12-11 17-41-55 GX013115.MP4")),
                         "017 2026-12-11 17-41-55 GX013115.mp4")
        self.assertEqual(clip_start("017 2026-12-11 17-41-55 GX013115.MP4").strftime("%H:%M:%S"), "17:41:55")
        self.assertIsNone(clip_start("001 2026-12-11 GX013101.MP4"))

    def test_copy_command(self):
        cmd = copy_command(gopro("023", rotation=-90, name="023 2026-12-11 18-45-50 GX.MP4"),
                           Path("c.MP4"), Path("o.mp4"), True)
        graph = cmd[cmd.index("-vf") + 1]
        self.assertLess(cmd.index("-display_rotation"), cmd.index("-i"))
        self.assertIn("scale_cuda=1280:720", graph)  # upright as it is: scaled on the GPU
        self.assertIn("023   %{pts\\:hms}", graph)
        self.assertIn("gmtime", graph)  # the time of day, from the name
        self.assertEqual((cmd[cmd.index("-g") + 1], cmd[cmd.index("-bf") + 1]), ("15", "0"))
        # turned upright by ffmpeg, or HDR: scaled on the CPU, after the rotation or the conversion
        cmd = copy_command(gopro("005", rotation=-90), Path("c.MP4"), Path("o.mp4"), False)
        self.assertNotIn("-display_rotation", cmd)
        self.assertNotIn("scale_cuda", cmd[cmd.index("-vf") + 1])
        cmd = copy_command(iphone(), Path("c.MOV"), Path("o.mp4"), False)
        graph = cmd[cmd.index("-vf") + 1]
        self.assertIn("tonemap=hable", graph)
        self.assertNotIn("gmtime", graph)

    def test_mlt_times(self):
        self.assertAlmostEqual(mlt_seconds("30"), 30 / FPS)
        # a clock time goes to the nearest frame, as MLT reads it
        self.assertAlmostEqual(mlt_seconds("00:01:02.345"), 1868 / FPS)
        self.assertAlmostEqual(mlt_seconds("00:01:24.491"), 2532 / FPS)
        self.assertAlmostEqual(mlt_seconds("00:00:01:15"), 1 + 15 / FPS)
        with self.assertRaises(UserError):
            mlt_seconds("ieri")

    def test_project_round_trip(self):
        segments = [Segment("001", 2, 8), Segment("002", 1, 9), Segment("001", 10, 22, speed=4, audio="ambiente"),
                    Segment("001", 12, 13, speed=0.25, audio="ambiente")]
        copies = {"001": Path("C:/v/copie-shotcut/001 GX01.mp4"), "002": Path("C:/v/copie-shotcut/002 IMG.mp4")}
        lengths = {"001": 899, "002": 599}
        pieces, warnings = read_project(project_xml(segments, copies, lengths))
        self.assertEqual(warnings, [])
        self.assertEqual([(p["clip"], p["velocita"]) for p in pieces],
                         [("001", 1), ("002", 1), ("001", 4), ("001", 0.25)])
        for p, s in zip(pieces, segments):
            self.assertAlmostEqual(p["da"], s.start, delta=s.speed / FPS)
            self.assertAlmostEqual(p["a"], s.end, delta=s.speed / FPS)
        # the frame grid alone changes nothing
        again, _ = carry(pieces, segments)
        self.assertEqual([(s["da"], s["a"]) for s in again], [(2, 8), (1, 9), (10, 22), (12, 13)])

    def test_reads_what_shotcut_saves(self):
        entries = """    <entry producer="chain0" in="00:00:02.002" out="00:00:04.972"/>
    <blank length="00:00:01.001"/>
    <entry producer="producer0" in="00:00:01.001" out="00:00:02.969">
      <filter id="f1"><property name="shotcut:filter">fadeInBrightness</property></filter>
    </entry>
    <entry producer="chain1" in="00:00:00.000" out="00:00:00.968"/>
    <entry producer="tractor0" in="00:00:00.000" out="00:00:00.967"/>
    <entry producer="chain0" in="00:00:11.011" out="00:00:12.980"/>"""
        transition = """<tractor id="tractor0" in="00:00:00.000" out="00:00:00.967">
    <property name="shotcut:transition">lumaMix</property>
    <track producer="chain1" in="00:00:01.001" out="00:00:01.968"/>
    <track producer="chain0" in="00:00:10.010" out="00:00:10.977"/>
  </tractor>"""
        pieces, warnings = read_project(shotcut_project(entries, transition,
                                                        '<entry producer="chain1" in="0" out="10"/>'))
        self.assertEqual([p["clip"] for p in pieces], ["001", "001", "002", "001"])
        self.assertAlmostEqual(pieces[0]["a"], 5.005, places=2)
        self.assertEqual(pieces[1]["velocita"], 4.0)
        self.assertAlmostEqual(pieces[1]["da"], 4.004, places=2)
        # the transition: a straight cut in its middle, half a second into each side
        self.assertAlmostEqual(pieces[2]["a"], 1.001 + 0.5, places=2)
        self.assertAlmostEqual(pieces[3]["da"], 10.010 + 0.5, places=2)
        text = " | ".join(warnings)
        for expected in ("spazio vuoto di 1.0 s", "fadeInBrightness", "timeremap", "transizione",
                         "traccia audio A1"):
            self.assertIn(expected, text)
        self.assertNotIn("loudness_meter", text)  # Shotcut's hidden filters do not count

    def test_settings_follow_the_pieces(self):
        old = [Segment("001", 0, 10, title="BUCO", fade="entrambe", light=0.2, audio="muto"),
               Segment("002", 0, 20, caption="Venerdì"), Segment("001", 20, 30, speed=4, audio="ambiente")]
        pieces = [{"clip": "001", "da": 0, "a": 4, "velocita": 1}, {"clip": "001", "da": 6, "a": 10, "velocita": 1},
                  {"clip": "001", "da": 20, "a": 30, "velocita": 2}]
        segments, lost = carry(pieces, old)
        self.assertEqual(segments[0], {"clip": "001", "da": 0, "a": 4, "audio": "muto", "luce": 0.2,
                                       "titolo": "BUCO", "dissolvenza": "entrata"})
        self.assertEqual(segments[1], {"clip": "001", "da": 6, "a": 10, "audio": "muto", "luce": 0.2,
                                       "dissolvenza": "uscita"})
        # the speed changed: the audio goes back to the default for the new speed
        self.assertEqual(segments[2], {"clip": "001", "da": 20, "a": 30, "velocita": 2})
        self.assertEqual(len(lost), 1)
        self.assertIn("«Venerdì»", lost[0])

    def test_an_open_project_shows_in_the_window_title(self):
        title = ('"shotcut.exe","1","Console","1","1 K","Running","PC\\\\u","0:00:01",'
                 '".Editing/videos/2026-12-11-gita/montaggio.mlt* - 1280x720 29.97fps 2can - Shotcut"')
        listing = subprocess.CompletedProcess([], 0, stdout=title, stderr="")
        with mock.patch("riprese_shotcut.run", return_value=listing):
            self.assertTrue(open_in_shotcut(Path("v/2026-12-11-gita/montaggio.mlt"), Path("v/2026-12-11-gita")))
            self.assertFalse(open_in_shotcut(Path("v/altra/montaggio.mlt"), Path("v/altra")))

    def test_autosave_is_named_after_the_project_path(self):
        with mock.patch.dict("os.environ", {"LOCALAPPDATA": "C:/Users/u/AppData/Local"}):
            path = autosave(Path("C:/v/montaggio.mlt"))
        self.assertEqual(path.parent.as_posix(), "C:/Users/u/AppData/Local/Meltytech/Shotcut/autosave")
        self.assertRegex(path.name, r"^[0-9a-f]{32}\.mlt$")


class PrepareTests(unittest.TestCase):
    def test_frame_times(self):
        self.assertEqual(len(frame_times(5, 10)), 3)
        self.assertEqual(len(frame_times(95, 10)), 10)
        self.assertEqual(len(frame_times(1000, 10)), 24)

    def test_sheet_layout(self):
        self.assertEqual(sheet_layout(6).split("|")[5], "0_216")


class TranscribeDockerTests(unittest.TestCase):
    def summary(self, **data):
        return subprocess.CompletedProcess([], 0, stdout=json.dumps(data) + "\n", stderr="")

    def test_opens_docker_once_and_tries_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            launcher = Path(tmp) / "trascrittore.ps1"
            launcher.write_text("", encoding="utf-8")
            answers = [self.summary(status="docker_not_running"),
                       self.summary(status="ok", transcript_json=str(Path(tmp) / "t.json"))]
            with mock.patch.object(comune, "TRANSCRIBER", launcher), \
                    mock.patch.object(comune, "run", side_effect=answers) as run, \
                    mock.patch.object(comune, "start_docker") as start:
                comune.transcribe(Path(tmp) / "audio.wav", Path(tmp), speakers=None)
            start.assert_called_once()
            self.assertNotIn("--speakers", run.call_args.args[0])

    def test_gives_up_when_docker_stays_down(self):
        with tempfile.TemporaryDirectory() as tmp:
            launcher = Path(tmp) / "trascrittore.ps1"
            launcher.write_text("", encoding="utf-8")
            down = self.summary(status="docker_not_running", message="Docker Desktop non è avviato")
            with mock.patch.object(comune, "TRANSCRIBER", launcher), \
                    mock.patch.object(comune, "run", return_value=down), \
                    mock.patch.object(comune, "start_docker"):
                with self.assertRaises(UserError):
                    comune.transcribe(Path(tmp) / "audio.wav", Path(tmp))


if __name__ == "__main__":
    unittest.main()
