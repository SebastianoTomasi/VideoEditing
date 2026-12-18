import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from array import array
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import comune  # noqa: E402
import riprese_monta  # noqa: E402
from comune import UserError  # noqa: E402
from riprese_audio import (  # noqa: E402
    CLICK, CROSS, HZ, LONG, add_at, build, clip_gain, gain_under, heard, lay_out, placed_sounds,
    sample_at, stretch_command,
)
from riprese_comune import (  # noqa: E402
    Clip, Segment, Sound, atempo, check_segments, clip_line, compact_transcript, edit_map, frames,
    list_clips, parse_probe, parse_segments, segment_command, sentences_by_clip, video_filter,
    write_clips,
)
from riprese_prepara import frame_times, sheet_layout  # noqa: E402
from riprese_shotcut import (  # noqa: E402
    FPS, autosave, carry, clip_start, copy_command, copy_name, mlt_seconds, open_in_shotcut, project_xml,
    read_project, sound_source,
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
            "meno di un fotogramma": Segment("001", 1, 1.01),
            "suono clip 009: la clip 009 non è": Segment("001", 0, 1, sounds=(Sound(clip="009", end=1),)),
            "cominciare dentro": Segment("001", 0, 1, sounds=(Sound(clip="002", at=1.5, end=1),)),
            "suono a.wav: l'inizio": Segment("001", 0, 1, sounds=(Sound(file="x/a.wav", start=1, end=1),)),
        }
        for expected, segment in cases.items():
            with self.subTest(expected=expected):
                problems = check_segments([segment], self.clips)
                self.assertTrue(any(expected in p for p in problems), problems)

    def test_edit_map(self):
        mapped = edit_map([Segment("001", 0, 4), Segment("001", 10, 18, speed=4, audio="ambiente")])
        self.assertEqual([(m["inizio"], m["fine"]) for m in mapped], [(0.0, 4.0), (4.0, 6.01)])

    def test_sounds(self):
        sound = {"file": "Suoni/a.wav", "inizio": 0.5, "da": 1, "a": 2, "guadagno": -4}
        segments, _ = parse_segments([{"clip": "001", "da": 0, "a": 5, "suoni": [sound]}])
        self.assertEqual(segments[0].sounds, (Sound(file="Suoni/a.wav", at=0.5, start=1, end=2, gain=-4),))
        for wrong in ({"a": 1}, {"file": "a.wav", "clip": "002", "a": 1}, {"file": "a.wav", "volume": 1}):
            with self.subTest(wrong=wrong), self.assertRaises(UserError):
                parse_segments([{"clip": "001", "da": 0, "a": 5, "suoni": [wrong]}])

    def test_a_missing_sound_file_is_found_before_rendering(self):
        with tempfile.TemporaryDirectory() as tmp:
            segments = [Segment("001", 0, 5, sounds=(Sound(file="a.wav", end=1),))]
            self.assertIn("non trovo a.wav", check_segments(segments, self.clips, Path(tmp))[0])
            (Path(tmp) / "a.wav").write_text("")
            self.assertEqual(check_segments(segments, self.clips, Path(tmp)), [])

    def test_pieces_of_a_split_have_the_frames_of_the_whole(self):
        # lengths rounded one by one would give 180 frames here, and everything after would move
        parts = [Segment("001", 2.01, 4.02), Segment("001", 4.02, 6.03), Segment("001", 6.03, 8.04)]
        self.assertEqual(sum(s.frames for s in parts), Segment("001", 2.01, 8.04).frames)
        self.assertEqual(Segment("001", 12, 13, speed=0.25).frames, 119)


class FilterTests(unittest.TestCase):
    def test_hlg_keeps_its_curve_pq_is_tonemapped_and_sdr_is_neither(self):
        hlg = video_filter(Segment("002", 0, 5), iphone(), 1920, 1080, "f", "t")
        self.assertTrue(hlg.startswith("zscale=tin=bt709:min=bt2020nc:pin=bt2020:"))
        self.assertNotIn("tonemap", hlg)
        pq = video_filter(Segment("001", 0, 5), gopro(transfer="smpte2084"), 1920, 1080, "f", "t")
        self.assertTrue(pq.startswith("zscale=tin=smpte2084:"))
        self.assertIn("tonemap=hable", pq)
        self.assertNotIn("zscale", video_filter(Segment("001", 0, 5), gopro(), 1920, 1080, "f", "t"))

    def test_every_clip_comes_out_in_tv_range(self):
        for clip in (gopro(), iphone()):
            graph = video_filter(Segment(clip.number, 0, 5), clip, 1920, 1080, "f", "t")
            self.assertIn("out_range=tv:out_color_matrix=bt709", graph)
            self.assertIn("setparams=range=tv:color_primaries=bt709", graph)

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

    def test_command_takes_exact_frames_and_no_audio(self):
        quality = {"w": 1920, "h": 1080, "cq": 26, "codec": "h264_nvenc"}
        cmd = segment_command(Segment("023", 1, 3, speed=0.5, audio="ambiente"), gopro("023"),
                              Path("c.mp4"), True, quality, "f", "t", Path("o.mp4"))
        # -display_rotation 0, not -noautorotate, which leaves the flag in the output
        self.assertEqual(cmd[cmd.index("-display_rotation") + 1], "0")
        self.assertLess(cmd.index("-display_rotation"), cmd.index("-i"))
        self.assertNotIn("-noautorotate", cmd)
        self.assertEqual(cmd[cmd.index("-frames:v") + 1], "120")
        self.assertIn("-an", cmd)
        self.assertEqual(cmd[cmd.index("-color_range") + 1], "tv")
        cmd = segment_command(Segment("001", 1, 3), gopro(), Path("c.mp4"), False, quality, "f", "t", Path("o.mp4"))
        self.assertNotIn("-display_rotation", cmd)
        # the first frame is the nearest to the start, not the next one
        self.assertAlmostEqual(float(cmd[cmd.index("-ss") + 1]), 30 / FPS - 0.5 / 119.88, places=3)


class AudioTests(unittest.TestCase):
    clips = {"001": gopro("001", duration=60.0), "002": iphone("002", duration=20.0)}

    def test_every_segment_starts_on_the_sample_of_its_frame(self):
        segments = [Segment("001", k / 3, k / 3 + 0.37, audio="muto" if k % 2 else "originale") for k in range(150)]
        frame = 0
        for s, stretch in zip(segments, lay_out(segments, self.clips)):
            if stretch:
                # 1601.6 samples a frame, never more than half a sample away, at the end as at the start
                self.assertLessEqual(abs(stretch.at - frame * 1601.6), 0.5)
                self.assertEqual(stretch.at + stretch.samples, sample_at(frame + s.frames))
            frame += s.frames

    def test_a_cut_cross_fades(self):
        first, second = lay_out([Segment("001", 0, 2), Segment("002", 5, 7)], self.clips)
        join = sample_at(60)
        self.assertEqual((first.at, first.samples), (0, join + CROSS))
        self.assertEqual((second.at, second.fade_in), (join - CROSS, 2 * CROSS))
        self.assertAlmostEqual(second.start, 150 / FPS - 0.05, places=3)
        self.assertEqual((first.fade_in, first.fade_out, second.fade_out), (CLICK, 2 * CROSS, CLICK))

    def test_a_split_piece_goes_on_and_a_muted_one_is_never_entered(self):
        parts = [Segment("001", 0, 2), Segment("001", 2, 4), Segment("001", 4, 5, audio="muto"),
                 Segment("002", 5, 7)]
        first, second, muted, after = lay_out(parts, self.clips)
        self.assertEqual((first.fade_out, second.fade_in), (0, 0))
        self.assertIsNone(muted)
        self.assertEqual((second.at + second.samples, second.fade_out), (sample_at(120), CLICK))
        self.assertEqual((after.at, after.fade_in), (sample_at(150), CLICK))

    def test_long_fades_and_the_end_of_a_clip(self):
        first, second = lay_out([Segment("001", 0, 2, fade="uscita"), Segment("002", 18, 20)], self.clips)
        self.assertEqual((first.samples, first.fade_out), (sample_at(60), LONG))
        first, _ = lay_out([Segment("002", 18, 20), Segment("001", 0, 2)], self.clips)
        self.assertEqual(first.fade_out, CLICK)  # the clip has nothing after its end to cross-fade with

    def test_sounds_have_their_place_and_the_segment_under_them(self):
        segments = [Segment("001", 0, 2), Segment("002", 5, 7, sounds=(Sound(file="a.wav", at=0.5, end=1),
                                                                      Sound(file="b.wav", at=1.8, end=1))),
                    Segment("001", 10, 12)]
        placed = placed_sounds(segments)
        self.assertEqual([(at, sound.file, under) for at, sound, under in placed],
                         [(60 + 15, "a.wav", 1), (60 + 54, "b.wav", 2)])

    def test_a_sound_follows_the_gain_of_what_is_heard_there(self):
        segments = [Segment("001", 0, 2), Segment("002", 5, 7, audio="muto"), Segment("003", 0, 2)]
        self.assertEqual(gain_under(2, segments, {"001": 5.0, "003": -2.0}), -2.0)
        self.assertEqual(gain_under(1, segments, {"003": -2.0}), -2.0)  # 002 is never heard
        self.assertEqual(gain_under(1, segments, {}), 0.0)

    def test_a_slowed_piece_stops_before_what_is_muted_after_it(self):
        # at half speed ambient audio runs 4 s past the piece: the muted second must not come back
        slow = Segment("001", 10, 14, speed=0.5, audio="ambiente")
        stretch = lay_out([slow, Segment("001", 14, 15, audio="muto"), Segment("001", 15, 20)], self.clips)[0]
        self.assertEqual(stretch.samples, sample_at(slow.frames))
        self.assertLessEqual(abs(stretch.sound - 4 * HZ), 1601)
        self.assertLessEqual(stretch.start + stretch.sound / HZ, 14 + 1 / FPS)
        cmd = stretch_command(slow, stretch, Path("c.mp4"), 0.0)
        self.assertIn(f"atrim=end_sample={stretch.sound},", cmd[cmd.index("-af") + 1])
        self.assertTrue(cmd[cmd.index("-af") + 1].endswith(f"apad,atrim=end_sample={stretch.samples}"))
        free = lay_out([slow, Segment("002", 0, 5)], self.clips)[0]
        self.assertEqual(free.sound, free.samples)

    def test_a_cross_fade_does_not_reach_a_muted_stretch_used_later(self):
        first, *_ = lay_out([Segment("001", 10, 14), Segment("002", 1, 3), Segment("001", 14, 15, audio="muto"),
                             Segment("002", 5, 6)], self.clips)
        self.assertEqual((first.samples, first.fade_out), (sample_at(frames(14) - frames(10)), CLICK))

    def test_modes(self):
        def graph(s):
            cmd = stretch_command(s, lay_out([s], self.clips)[0], Path("c.mp4"), 3.0)
            return cmd[cmd.index("-af") + 1], float(cmd[cmd.index("-t") + 1])
        follows, length = graph(Segment("001", 0, 4, speed=2))
        self.assertIn("atempo=2.0000,volume=3.0dB,volume=1.0", follows)
        self.assertAlmostEqual(length, 4.2, places=1)
        ambient, length = graph(Segment("001", 0, 4, speed=2, audio="ambiente"))
        self.assertNotIn("atempo", ambient)
        self.assertIn("volume=3.0dB,volume=0.6", ambient)
        self.assertAlmostEqual(length, 2.2, places=1)
        self.assertEqual(lay_out([Segment("001", 0, 4, audio="muto")], self.clips), [None])

    def test_gain_of_a_clip_is_limited(self):
        self.assertEqual([clip_gain(x) for x in (-26.0, -40.0, -5.0, -70.0)], [6.0, 13.0, -8.0, 0.0])

    def test_loudness_is_measured_on_what_is_heard(self):
        segments = [Segment("001", 0, 8, speed=4, audio="ambiente"), Segment("001", 20, 25, audio="muto"),
                    Segment("002", 3, 5, audio="muto", sounds=(Sound(clip="002", start=3, end=5),))]
        self.assertEqual(heard(segments), {"001": [(0, 2.0)], "002": [(3, 2)]})

    def test_samples_are_added_and_stay_on_the_timeline(self):
        with tempfile.TemporaryFile() as timeline:
            timeline.write(array("f", [1, 1] * 4).tobytes())
            add_at(timeline, 2, array("f", [0.5, 0.25] * 4).tobytes())
            add_at(timeline, -1, array("f", [9, 9, 2, 2]).tobytes())
            timeline.seek(0)
            self.assertEqual(list(array("f", timeline.read())), [3, 3, 1, 1, 1.5, 1.25, 1.5, 1.25])

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_build_puts_every_sound_on_its_sample(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            # a click every second: where one lands tells where its segment was put
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "aevalsrc='0.5*lt(mod(n,48000),48)':s=48000:d=10", str(folder / "001 a.wav")], check=True)
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "aevalsrc='0.25*between(n,24000,24047)':s=48000:d=1", str(folder / "colpo.wav")],
                           check=True)
            clips = {"001": gopro("001", name="001 a.wav", duration=10.0)}
            segments = [Segment("001", 0.5, 1.5), Segment("001", 3.5, 4.5, audio="muto",
                                                          sounds=(Sound(file="colpo.wav", at=0.2, end=1),)),
                        Segment("001", 6.5, 7.5)]
            with mock.patch("riprese_audio.clip_gains", return_value={"001": 0.0}):
                build(segments, clips, folder, folder, folder / "audio.f32")
            samples = array("f", (folder / "audio.f32").read_bytes())[::2]
            self.assertEqual(len(samples), sample_at(sum(s.frames for s in segments)))
            peaks = [i for i, x in enumerate(samples) if abs(x) > 0.1 and abs(samples[i - 1]) <= 0.1]
            expected = [HZ - sample_at(frames(0.5)),
                        sample_at(30 + frames(0.2)) + HZ // 2,
                        sample_at(60) + 7 * HZ - round(frames(6.5) * 1601.6)]
            self.assertEqual(len(peaks), 3, peaks)
            for found, wanted in zip(peaks, expected):
                self.assertLessEqual(abs(found - wanted), 1)


class RenderTests(unittest.TestCase):
    """riprese_monta.py on a real folder, with ffmpeg replaced: which segments it renders, joins, and deletes."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        self.work = self.folder / "segmenti_tmp" / "anteprima"
        write_clips(self.folder, Path("C:/clip"), [gopro("001", duration=60.0), iphone("002")])
        self.breaks_at = None

    def fake_run(self, cmd):
        """Write what ffmpeg would: a segment's file holds its frames' count and the filters that made them."""
        output = Path(cmd[-1])
        if cmd[0] == "ffprobe":
            return subprocess.CompletedProcess(cmd, 0, output.read_text(encoding="utf-8").split()[0], "")
        if "concat" in cmd:
            listing = (self.work / "lista.txt").read_text(encoding="utf-8").splitlines()
            self.joined = [Path(line[len("file '"):-1]) for line in listing]
            self.assertTrue(all(p.exists() for p in self.joined))
            output.write_text("montaggio", encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        output.write_text(f"{cmd[cmd.index('-frames:v') + 1]} {cmd[cmd.index('-ss') + 1]}", encoding="utf-8")
        if len(self.rendered) == self.breaks_at:
            return subprocess.CompletedProcess(cmd, 1, "", "disco pieno")
        self.rendered.append(cmd[cmd.index("-ss") + 1])
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def render(self, *segments, solo=None, unrotated=()):
        """Run the script on these segments; how many it rendered, None joined if it stopped before that."""
        data = {"senza_rotazione": list(unrotated), "segmenti": list(segments)}
        (self.folder / "segmenti.json").write_text(json.dumps(data), encoding="utf-8")
        self.rendered, self.joined = [], None
        argv = ["riprese_monta.py", str(self.folder), *(["--solo", solo] if solo else [])]

        def build(segments, clips, clip_folder, folder, timeline):
            timeline.write_bytes(b"")

        def level(timeline, leveled):
            leveled.write_bytes(b"")
            return "anull"

        with mock.patch.object(sys, "argv", argv), mock.patch("builtins.print"), \
                mock.patch.multiple("riprese_monta", run=self.fake_run, build=build, level=level):
            riprese_monta.main()
        return len(self.rendered)

    def files(self):
        return sorted(p.name for p in self.work.glob("*.mp4"))

    @staticmethod
    def segment(start, end, clip="001", **kw):
        return {"clip": clip, "da": start, "a": end, **kw}

    def test_a_split_renders_only_its_pieces(self):
        s = self.segment
        before, after = s(0, 5), [s(30, 35), s(2, 6, "002"), s(40, 45)]
        self.assertEqual(self.render(before, s(10, 20), *after), 5)
        self.assertEqual(self.render(before, s(10, 20), *after), 0)
        split = [s(10, 14), s(14, 15, audio="muto"), s(15, 20)]
        self.assertEqual(self.render(before, *split, *after), 3)
        self.assertEqual([p.read_text(encoding="utf-8").split()[0] for p in self.joined],
                         [str(Segment(x["clip"], x["da"], x["a"]).frames) for x in [before, *split, *after]])

    def test_removing_or_moving_a_piece_renders_nothing(self):
        a, b, c = self.segment(0, 5), self.segment(10, 20), self.segment(30, 35)
        self.render(a, b, c)
        first, _, last = self.joined
        self.assertEqual(self.render(c, a), 0)
        self.assertEqual(self.joined, [last, first])
        self.assertEqual(len(self.files()), 2)  # the piece removed does not stay behind

    def test_an_interrupted_render_goes_on_from_where_it_stopped(self):
        pieces = [self.segment(i * 5, i * 5 + 4) for i in range(5)]
        self.breaks_at = 3
        with self.assertRaises(UserError):
            self.render(*pieces)
        self.assertIsNone(self.joined)
        self.breaks_at = None
        self.assertEqual(self.render(*pieces), 2)
        self.assertEqual(len(self.files()), 5)  # the piece stopped halfway is gone

    def test_equal_segments_share_a_file(self):
        a, b = self.segment(0, 5), self.segment(10, 20)
        self.assertEqual(self.render(a, b, a), 2)
        self.assertEqual(self.joined[0], self.joined[2])
        self.assertEqual(self.render(a, b, a, solo="0,2"), 1)
        self.assertEqual(len(self.joined), 3)

    def test_solo_renders_what_it_is_given_and_waits_for_the_rest(self):
        a, b, c = self.segment(0, 5), self.segment(10, 20), self.segment(30, 35)
        self.render(a, b, c)
        self.assertEqual(self.render(a, b, c, solo="1"), 1)  # again, though it was done
        self.assertEqual(len(self.joined), 3)
        a, b = self.segment(0, 6), self.segment(10, 21)
        self.assertEqual(self.render(a, b, c, solo="1"), 1)
        self.assertIsNone(self.joined)  # the first one changed and is not rendered yet
        self.assertEqual(len(self.files()), 4)  # nothing is deleted before the edit is joined
        self.assertEqual(self.render(a, b, c), 1)
        self.assertEqual(len(self.files()), 3)

    def test_only_what_changes_the_frames_renders_again(self):
        s = self.segment(2, 6, "002")
        self.render(s)
        self.assertEqual(self.render({**s, "audio": "muto", "suoni": [{"clip": "001", "a": 1}]}), 0)
        self.assertEqual(self.render({**s, "da": 2.004}), 0)  # the same frame
        for change in ({"scritta": "Venerdì"}, {"luce": 0.2}, {"velocita": 2}, {"dissolvenza": "entrata"}):
            self.assertEqual(self.render({**s, **change}), 1, change)
        self.assertEqual(self.render(s, unrotated=["002"]), 1)

    def test_only_its_own_files_are_deleted(self):
        self.work.mkdir(parents=True)
        others = ["000.mp4", "001 provino.mp4", "001-prova.mp4"]
        for name in others:
            (self.work / name).write_text("", encoding="utf-8")
        outside = self.folder / "001-0123456789abcdef.mp4"
        outside.write_text("", encoding="utf-8")
        self.render(self.segment(0, 5))
        self.render(self.segment(0, 6))
        self.assertEqual(len(self.files()), len(others) + 1)
        self.assertTrue(all((self.work / name).exists() for name in others) and outside.exists())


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
        self.assertIn("zscale=tin=bt709", graph)  # the same conversion as the edit's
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
        # a frame trimmed in Shotcut does
        pieces[0]["a"] = round(pieces[0]["a"] - 1 / FPS, 3)
        self.assertEqual(parse_segments(carry(pieces, segments)[0])[0][0].frames, segments[0].frames - 1)

    def test_every_piece_has_its_own_producer(self):
        segments = [Segment("001", 0, 2), Segment("001", 4, 6), Segment("001", 8, 12, speed=4, audio="ambiente"),
                    Segment("001", 12, 16, speed=4, audio="ambiente"),
                    Segment("001", 20, 21, sounds=(Sound(file="a.wav", end=1), Sound(file="a.wav", at=0.5, end=1)))]
        root = ET.fromstring(project_xml(segments, {"001": Path("C:/v/copie-shotcut/001 a.mp4")}, {"001": 899},
                                         {"a.wav": (Path("C:/v/a.wav"), 40)}))
        used = [e.get("producer") for playlist in root.findall("playlist") for e in playlist.findall("entry")]
        self.assertEqual(len(used), 1 + 1 + 5 + 2)  # the Playlist, the background, V1, the audio tracks
        self.assertEqual(len(set(used)), len(used))
        defined = [el.get("id") for el in root if el.tag in ("chain", "producer")]
        self.assertEqual(sorted(defined), sorted(used))

    def test_muted_pieces_and_sounds_round_trip(self):
        segments = [Segment("001", 0, 10), Segment("001", 10, 11, audio="muto", sounds=(
                        Sound(file="Suoni/a.wav", at=0.1, end=1.2, gain=-4.5),
                        Sound(clip="002", at=0.5, start=3, end=5))),
                    Segment("001", 11, 20), Segment("001", 20, 24, speed=4, audio="muto")]
        copies = {"001": Path("C:/v/copie-shotcut/001 GX01.mp4"), "002": Path("C:/v/copie-shotcut/002 IMG.mp4")}
        text = project_xml(segments, copies, {"001": 899, "002": 599}, {"Suoni/a.wav": (Path("C:/v/Suoni/a.wav"), 60)})
        self.assertEqual(text.count('hide="video"'), 2)  # they overlap: two audio tracks
        pieces, warnings = read_project(text)
        self.assertEqual(warnings, [])
        self.assertEqual([p["muto"] for p in pieces], [False, True, False, True])
        self.assertEqual([len(p["suoni"]) for p in pieces], [0, 2, 0, 0])
        for piece in pieces:
            for sound in piece["suoni"]:
                sound.update(sound_source(sound.pop("file"), Path("C:/v"), self.clips))
        again, _ = parse_segments(carry(pieces, segments)[0])
        self.assertEqual([s.audio for s in again], [s.audio for s in segments])
        for found, wanted in zip(again[1].sounds, segments[1].sounds):
            self.assertEqual((found.file, found.clip, found.gain), (wanted.file, wanted.clip, wanted.gain))
            self.assertEqual((frames(found.at), frames(found.start), found.frames),
                             (frames(wanted.at), frames(wanted.start), wanted.frames))

    def test_a_sound_file_is_named_from_the_video_folder(self):
        video = Path("C:/v/gita")
        for resource, expected in (("C:\\v\\gita\\Suoni\\a.wav", {"file": "Suoni/a.wav"}),
                                   ("Suoni/a.wav", {"file": "Suoni/a.wav"}),
                                   ("D:/musica/b.mp3", {"file": "D:/musica/b.mp3"}),
                                   ("C:/v/gita/copie-shotcut/002 IMG.mp4", {"clip": "002"})):
            with self.subTest(resource=resource):
                self.assertEqual(sound_source(resource, video, self.clips), expected)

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
        for expected in ("spazio vuoto di 1.0 s", "fadeInBrightness", "timeremap", "transizione"):
            self.assertIn(expected, text)
        self.assertEqual([len(p["suoni"]) for p in pieces], [1, 0, 0, 0])
        self.assertNotIn("loudness_meter", text)  # Shotcut's hidden filters do not count

    MUTED = """<chain id="muto" out="00:00:29.997">
    <property name="resource">C:/video/copie-shotcut/001 GX01.mp4</property>
    <filter id="f1"{range}><property name="shotcut:filter">muteVolume</property>{more}</filter>
  </chain>
  <chain id="suono" out="00:00:00.968">
    <property name="resource">C:/video/Suoni/a.wav</property>
    <filter id="f2"><property name="level">{level}</property>
      <property name="shotcut:filter">audioGain</property></filter>
  </chain>"""

    def saved(self, entries, track="", **values):
        """Read a project with the producers of MUTED, whose filters the values change."""
        values = {"range": "", "more": "", "level": "-4", **values}
        return read_project(shotcut_project(entries, self.MUTED.format(**values), track))

    def test_reads_the_mute_filter(self):
        entry = '<entry producer="muto" in="00:00:01.001" out="00:00:02.969"/>'  # frames 30-89
        spans = lambda pieces: [(round(p["da"] * FPS), round(p["a"] * FPS), p["muto"]) for p in pieces]
        self.assertEqual(spans(self.saved(entry)[0]), [(30, 90, True)])
        self.assertEqual(spans(self.saved(entry, range=' out="00:00:29.997"')[0]), [(30, 90, True)])
        # on part of the piece only: the piece is split there
        self.assertEqual(spans(self.saved(entry, range=' in="40" out="49"')[0]),
                         [(30, 40, False), (40, 50, True), (50, 90, False)])
        # switched off with its check box
        off = self.saved(entry, more='<property name="disable">1</property>')[0]
        self.assertEqual(spans(off), [(30, 90, False)])

    def test_reads_the_sounds_with_their_place_and_gain(self):
        entries = """<entry producer="chain0" in="00:00:02.002" out="00:00:03.970"/>
    <entry producer="chain0" in="00:00:05.005" out="00:00:06.973"/>"""  # two pieces of 60 frames
        track = '<blank length="00:00:02.502"/><entry producer="suono" in="00:00:00.100" out="00:00:00.968"/>'
        pieces, warnings = self.saved(entries, track)
        self.assertEqual(warnings, [])
        self.assertEqual(pieces[0]["suoni"], [])
        self.assertEqual(pieces[1]["suoni"], [{"file": "C:/video/Suoni/a.wav", "inizio": 0.501, "da": 0.1,
                                               "a": 1.001, "guadagno": -4.0}])
        # muted on a part, it loses that part; muted whole, it does not pass, and that is said
        mute = """<entry producer="suono" in="0" out="28"><filter in="{}" out="{}">
      <property name="shotcut:filter">muteVolume</property></filter></entry>"""
        pieces, warnings = self.saved(entries, mute.format(10, 19))
        self.assertEqual([(round(s["inizio"] * FPS), round(s["da"] * FPS), round(s["a"] * FPS))
                          for s in pieces[0]["suoni"]], [(0, 0, 10), (20, 20, 29)])
        self.assertEqual(warnings, [])
        pieces, warnings = self.saved(entries, mute.format(0, 28))
        self.assertEqual(pieces[0]["suoni"], [])
        self.assertIn("è muto in Shotcut", warnings[0])
        _, warnings = self.saved(entries, '<blank length="110"/><entry producer="suono" in="0" out="28"/>')
        self.assertIn("continua oltre la fine", warnings[0])
        # a volume that changes over time cannot pass: it is reported
        pieces, warnings = self.saved(entries, track, level="00:00:00.000=-4;00:00:00.500=0")
        self.assertNotIn("guadagno", pieces[1]["suoni"][0])
        self.assertIn("cambia nel tempo", warnings[0])

    def test_a_gap_moves_the_sounds_after_it_with_their_piece(self):
        entries = """<entry producer="chain0" in="0" out="59"/><blank length="30"/>
    <entry producer="chain0" in="90" out="149"/>"""
        for start, piece, place, warned in ((100, 1, 10, False), (70, 1, 0, True), (50, 0, 50, True)):
            with self.subTest(start=start):
                track = f'<blank length="{start}"/><entry producer="suono" in="0" out="28"/>'
                pieces, warnings = self.saved(entries, track)
                self.assertEqual([len(p["suoni"]) for p in pieces], [int(piece == 0), int(piece == 1)])
                self.assertEqual(round(pieces[piece]["suoni"][0]["inizio"] * FPS), place)
                self.assertEqual(any("passa su uno spazio vuoto" in w for w in warnings), warned)
        _, warnings = self.saved(entries, '<blank length="200"/><entry producer="suono" in="0" out="28"/>')
        self.assertIn("dopo la fine del video", warnings[-1])

    def test_a_muted_audio_track_does_not_pass(self):
        text = shotcut_project('<entry producer="chain0" in="0" out="59"/>', "",
                               '<entry producer="chain0" in="0" out="9"/>')
        pieces, warnings = read_project(text.replace('hide="video"', 'hide="both"'))
        self.assertEqual(pieces[0]["suoni"], [])
        self.assertIn("è spenta in Shotcut", warnings[0])

    def test_a_transition_keeps_every_frame(self):
        for length in (1, 2, 31):
            transition = f"""<tractor id="tractor0" in="0" out="{length - 1}">
    <track producer="chain1" in="30" out="{29 + length}"/><track producer="chain0" in="300" out="{299 + length}"/>
  </tractor>"""
            entries = f"""<entry producer="chain1" in="0" out="29"/>
    <entry producer="tractor0" in="0" out="{length - 1}"/>
    <entry producer="chain0" in="{300 + length}" out="400"/>"""
            pieces, _ = read_project(shotcut_project(entries, transition))
            segments, _ = parse_segments(carry(pieces, [])[0])
            self.assertEqual([s.frames for s in segments], [30 + length // 2, 101 - length // 2])

    def test_settings_follow_the_pieces(self):
        old = [Segment("001", 0, 10, title="BUCO", fade="entrambe", light=0.2, audio="muto"),
               Segment("002", 0, 20, caption="Venerdì"), Segment("001", 20, 30, speed=4, audio="ambiente")]
        pieces = [{"clip": "001", "da": 0, "a": 4, "velocita": 1, "muto": True, "suoni": []},
                  {"clip": "001", "da": 6, "a": 10, "velocita": 1, "muto": True, "suoni": []},
                  {"clip": "001", "da": 20, "a": 30, "velocita": 2, "muto": False, "suoni": []}]
        segments, lost = carry(pieces, old)
        self.assertEqual(segments[0], {"clip": "001", "da": 0, "a": 4, "audio": "muto", "luce": 0.2,
                                       "titolo": "BUCO", "dissolvenza": "entrata"})
        self.assertEqual(segments[1], {"clip": "001", "da": 6, "a": 10, "audio": "muto", "luce": 0.2,
                                       "dissolvenza": "uscita"})
        # the speed changed: the audio goes back to the default for the new speed
        self.assertEqual(segments[2], {"clip": "001", "da": 20, "a": 30, "velocita": 2})
        self.assertEqual(len(lost), 2)
        self.assertIn("«BUCO» sta su un pezzo solo", lost[0])
        self.assertIn("«Venerdì» (clip 002 0–20) non c'è più", lost[1])
        # a piece whose Mute filter was removed in Shotcut is heard again, and that is said
        pieces[0]["muto"] = False
        segments, told = carry(pieces, old)
        self.assertNotIn("audio", segments[0])
        self.assertIn("era muta", told[0])

    def test_a_text_cut_short_by_a_split_is_reported(self):
        def piece(start, end, muted=False, speed=1):
            return {"clip": "001", "da": start, "a": end, "velocita": speed, "muto": muted, "suoni": []}
        old = [Segment("001", 10, 30, caption="Venerdì", fade="entrata")]
        told = carry([piece(10, 10.5), piece(10.5, 11, True), piece(11, 30)], old)[1]
        self.assertEqual(len(told), 2)
        self.assertIn("«Venerdì»", told[0])
        self.assertIn("dissolvenza in entrata", told[1])
        self.assertEqual(carry([piece(10, 20), piece(20, 21, True), piece(21, 30)], old)[1], [])
        self.assertIn("fino a 30.0", carry([piece(10, 20, speed=0.5)], old)[1][0])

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
