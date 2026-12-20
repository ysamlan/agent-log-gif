"""Tests for the GIF output backend."""

import subprocess

import pytest
from PIL import Image

from agent_log_gif.backends.gif import (
    _build_palette,
    _optimize_with_gifsicle,
    _rotate_frames,
    save_gif,
)

# save_gif now uses frame diffing by default and takes a gifsicle= parameter.
# Tests below disable gifsicle post-processing for speed/isolation.
from agent_log_gif.frame_store import FrameStore
from conftest import make_frame, make_striped_frame


class TestSaveGif:
    def test_creates_gif_file(self, tmp_path):
        """Output file exists and is a GIF."""
        frames = [make_frame("red"), make_frame("blue"), make_frame("green")]
        output = tmp_path / "test.gif"
        result = save_gif(frames, output)

        assert result == output
        assert output.exists()
        assert output.stat().st_size > 0

        # Verify it's actually a GIF
        with Image.open(output) as img:
            assert img.format == "GIF"

    def test_gif_is_animated(self, tmp_path):
        """Output GIF has multiple frames."""
        # First frame contains all colors so the global palette includes them
        frames = [
            make_striped_frame((255, 0, 0), (0, 0, 255), (0, 128, 0)),
            make_frame("blue"),
            make_frame("green"),
        ]
        output = tmp_path / "test.gif"
        save_gif(frames, output)

        with Image.open(output) as img:
            assert img.is_animated
            assert img.n_frames == 3

    def test_single_frame(self, tmp_path):
        """Single frame produces a valid GIF."""
        frames = [make_frame("red")]
        output = tmp_path / "test.gif"
        save_gif(frames, output)

        with Image.open(output) as img:
            assert img.format == "GIF"

    def test_empty_frames_raises(self, tmp_path):
        """Empty frame list raises ValueError."""

        with pytest.raises(ValueError, match="empty"):
            save_gif([], tmp_path / "test.gif")

    def test_creates_parent_dirs(self, tmp_path):
        """Parent directories are created if needed."""
        output = tmp_path / "sub" / "dir" / "test.gif"
        frames = [make_frame("red")]
        save_gif(frames, output)
        assert output.exists()

    def test_durations_preserved(self, tmp_path):
        """Frame durations are set correctly."""
        # First frame contains all colors so global palette includes them
        frames = [
            (make_striped_frame((255, 0, 0), (0, 0, 255), (0, 128, 0))[0], 100),
            make_frame("blue", 200),
            make_frame("green", 500),
        ]
        output = tmp_path / "test.gif"
        save_gif(frames, output)

        with Image.open(output) as img:
            # GIF stores duration per frame
            durations = []
            for i in range(img.n_frames):
                img.seek(i)
                durations.append(img.info.get("duration", 0))
            assert durations == [100, 200, 500]

    def test_accepts_frame_store(self, tmp_path):
        """save_gif works with FrameStore input."""
        store = FrameStore()
        store.append(Image.new("RGB", (100, 100), "red"), 100)
        store.append(Image.new("RGB", (100, 100), "blue"), 200)
        output = tmp_path / "test.gif"
        save_gif(store, output)

        with Image.open(output) as img:
            assert img.is_animated
            assert img.n_frames == 2

    @pytest.mark.parametrize("offset", [0, 37.5, 100])
    def test_frame_store_decodes_on_demand(self, tmp_path, monkeypatch, offset):
        store = FrameStore()
        for color in ("red", "blue", "green", "yellow", "blue", "green"):
            store.append(*make_frame(color))

        decoded = 0
        decompress = store._decompress
        save = Image.Image.save

        def record_decode(data, width, height):
            nonlocal decoded
            decoded += 1
            return decompress(data, width, height)

        def check_first_frame(image, *args, **kwargs):
            # Only the palette frame should be decoded before Pillow starts saving.
            assert decoded == 1
            return save(image, *args, **kwargs)

        monkeypatch.setattr(store, "_decompress", record_decode)
        monkeypatch.setattr(Image.Image, "save", check_first_frame)
        save_gif(store, tmp_path / "stream.gif", loop_offset=offset, gifsicle=False)
        assert decoded == len(store)

    @pytest.mark.parametrize("offset,start", [(0, 0), (37.5, 1), (75, 3), (100, 0)])
    @pytest.mark.parametrize("loop", [False, True])
    def test_frame_store_matches_ordered_iterable(self, tmp_path, offset, start, loop):
        frames = [
            make_frame("red", 10),
            make_frame("blue", 100),
            make_frame("blue", 200),
            make_striped_frame((255, 0, 0), (0, 0, 255), duration_ms=300),
        ]
        store = FrameStore()
        for frame in frames:
            store.append(*frame)
        options = dict(
            gifsicle=False, loop=loop, palette_seeds=[(255, 0, 0), (0, 0, 255)]
        )
        expected = tmp_path / "expected.gif"
        actual = tmp_path / "actual.gif"
        save_gif(iter(frames[start:] + frames[:start]), expected, **options)
        save_gif(store, actual, loop_offset=offset, **options)
        assert actual.read_bytes() == expected.read_bytes()

    def test_empty_and_single_frame_store(self, tmp_path):
        store = FrameStore()
        output = tmp_path / "single.gif"
        with pytest.raises(ValueError, match="empty"):
            save_gif(store, output, gifsicle=False)
        store.append(*make_frame("red", 70))
        save_gif(store, output, loop_offset=50, gifsicle=False)
        with Image.open(output) as gif:
            assert gif.n_frames == 1
            assert gif.info["duration"] == 70


class TestGlobalPalette:
    def test_global_palette_shared_across_frames(self):
        """All frames quantize to the same palette indices via _build_palette."""
        frame1 = Image.new("RGB", (100, 100), (255, 0, 0))
        frame2 = Image.new("RGB", (100, 100), (0, 0, 255))
        palette_ref = _build_palette(frame1)

        q1 = frame1.quantize(palette=palette_ref, dither=Image.Dither.NONE)
        q2 = frame2.quantize(palette=palette_ref, dither=Image.Dither.NONE)

        # Both should use the same palette object for mapping
        assert q1.getpalette() == q2.getpalette()

        # Frame 1 and 2 should use different indices but from the same palette
        idx1 = set(q1.tobytes())
        idx2 = set(q2.tobytes())
        assert len(idx1) == 1  # solid red → single index
        assert len(idx2) == 1  # solid blue → single index
        assert idx1 != idx2  # different colors → different indices

    def test_no_dithering_produces_clean_quantization(self, tmp_path):
        """Solid-color frame quantizes to a single color (no dither noise)."""
        img = Image.new("RGB", (100, 100), (40, 42, 54))
        frames = [(img, 100)]
        output = tmp_path / "test.gif"
        save_gif(frames, output)

        with Image.open(output) as gif:
            rgb = gif.convert("RGB")
            colors = rgb.getcolors()
            # With no dithering, a solid-color image should have exactly 1 color
            assert len(colors) == 1

    def test_palette_seeds_included(self):
        """Seed colors not in the frame appear in the built palette."""
        frame = Image.new("RGB", (100, 100), (0, 0, 0))
        seeds = [(255, 0, 0), (0, 255, 0), (0, 0, 255)]
        palette_ref = _build_palette(frame, palette_seeds=seeds)

        palette = palette_ref.getpalette()
        palette_colors = set()
        for i in range(0, len(palette), 3):
            palette_colors.add((palette[i], palette[i + 1], palette[i + 2]))

        for seed in seeds:
            assert seed in palette_colors, f"Seed {seed} not found in palette"

    def test_palette_seeds_survive_quantization(self, tmp_path):
        """Seeded color renders correctly in a frame that uses it."""
        # Frame 1: all red. Frame 2: all green (seeded but not in frame 1).
        frame1 = Image.new("RGB", (100, 100), (255, 0, 0))
        frame2 = Image.new("RGB", (100, 100), (0, 255, 0))
        seeds = [(0, 255, 0)]
        output = tmp_path / "test.gif"
        save_gif([(frame1, 100), (frame2, 100)], output, palette_seeds=seeds)

        with Image.open(output) as gif:
            gif.seek(1)
            rgb = gif.convert("RGB")
            colors = rgb.getcolors()
            # Frame 2 should render as exact green
            assert len(colors) == 1
            assert colors[0][1] == (0, 255, 0)

    def test_colors_parameter(self, tmp_path):
        """save_gif(..., colors=64) produces a valid animated GIF."""
        frames = [make_frame("red"), make_frame("blue")]
        output = tmp_path / "test.gif"
        save_gif(frames, output, colors=64)

        with Image.open(output) as img:
            assert img.format == "GIF"
            assert img.is_animated
            assert img.n_frames == 2

    def test_colors_produces_smaller_file(self, tmp_path):
        """Gradient frames: colors=64 file <= colors=256 file."""

        # Create frames with many colors (gradient)
        def gradient_frame():
            img = Image.new("RGB", (200, 200))
            for x in range(200):
                for y in range(200):
                    img.putpixel((x, y), (x % 256, y % 256, (x + y) % 256))
            return (img, 100)

        frames_256 = [gradient_frame(), gradient_frame()]
        frames_64 = [gradient_frame(), gradient_frame()]

        out_256 = tmp_path / "test_256.gif"
        out_64 = tmp_path / "test_64.gif"

        save_gif(frames_256, out_256, colors=256)
        save_gif(frames_64, out_64, colors=64)

        assert out_64.stat().st_size <= out_256.stat().st_size


class TestFrameDiffing:
    def test_framediff_produces_valid_animated_gif(self, tmp_path):
        """Frame-diffed GIF with different frames is a valid animation."""
        # First frame has all colors so the global palette includes them
        frames = [
            make_striped_frame((255, 0, 0), (0, 0, 255), (0, 128, 0)),
            make_frame("blue"),
            make_frame("green"),
        ]
        output = tmp_path / "test.gif"
        save_gif(frames, output, gifsicle=False)

        with Image.open(output) as gif:
            assert gif.is_animated
            assert gif.n_frames == 3

    def test_framediff_preserves_visual_content(self, tmp_path):
        """Last frame of a frame-diffed GIF has the correct content."""
        # Use a striped first frame so all colors make it into the palette
        frames = [
            make_striped_frame((255, 0, 0), (0, 255, 0), (0, 0, 255)),
            make_frame("green"),
            make_frame("blue"),
        ]
        output = tmp_path / "test.gif"
        save_gif(frames, output, gifsicle=False)

        with Image.open(output) as gif:
            gif.seek(2)
            rgb = gif.convert("RGB")
            colors = rgb.getcolors()
            assert len(colors) == 1
            assert colors[0][1] == (0, 0, 255)

    def test_gifsicle_false_skips_postprocessing(self, monkeypatch, tmp_path):
        """gifsicle=False prevents calling gifsicle."""
        called = []
        monkeypatch.setattr(subprocess, "run", lambda *a, **kw: called.append(1))
        frames = [make_frame("red"), make_frame("blue")]
        output = tmp_path / "test.gif"
        save_gif(frames, output, gifsicle=False)
        assert len(called) == 0

    def test_disposal_is_asis(self, tmp_path):
        """Frame-diffed GIF uses disposal=1 (do not dispose)."""
        frames = [make_frame("red"), make_frame("blue")]
        output = tmp_path / "test.gif"
        save_gif(frames, output, gifsicle=False)

        with Image.open(output) as gif:
            # Frame 0 disposal
            assert gif.disposal_method in (0, 1)  # asis / do not dispose

    def test_loop_true_produces_infinite_loop(self, tmp_path):
        """loop=True (default) writes NETSCAPE extension with loop=0."""
        frames = [make_frame("red"), make_frame("blue")]
        output = tmp_path / "test.gif"
        save_gif(frames, output, gifsicle=False, loop=True)

        with Image.open(output) as gif:
            assert gif.info.get("loop") == 0

    def test_loop_false_produces_no_loop(self, tmp_path):
        """loop=False omits NETSCAPE extension so the GIF plays once."""
        frames = [make_frame("red"), make_frame("blue")]
        output = tmp_path / "test.gif"
        save_gif(frames, output, gifsicle=False, loop=False)

        with Image.open(output) as gif:
            # No NETSCAPE extension → no "loop" key in info
            assert "loop" not in gif.info

    def test_default_loop_is_true(self, tmp_path):
        """Default behavior (no loop= arg) loops infinitely."""
        frames = [make_frame("red"), make_frame("blue")]
        output = tmp_path / "test.gif"
        save_gif(frames, output, gifsicle=False)

        with Image.open(output) as gif:
            assert gif.info.get("loop") == 0


class TestGifsicleInvocation:
    def test_gifsicle_uses_o2(self, monkeypatch, tmp_path):
        """gifsicle is called with -O2 (not -O3)."""
        gif_path = tmp_path / "test.gif"
        gif_path.write_bytes(b"gif")
        optimized_path = gif_path.with_suffix(".opt.gif")
        optimized_path.write_bytes(b"smaller")
        recorded = {}

        monkeypatch.setattr(
            "agent_log_gif.backends.gif.shutil.which", lambda name: "/usr/bin/gifsicle"
        )

        def fake_run(cmd, check=False, stderr=None):
            recorded["cmd"] = cmd
            recorded["check"] = check
            recorded["stderr"] = stderr
            return subprocess.CompletedProcess(cmd, 0)

        monkeypatch.setattr(subprocess, "run", fake_run)

        _optimize_with_gifsicle(gif_path)

        assert "-O2" in recorded["cmd"]
        assert "--lossy=80" in recorded["cmd"]
        assert recorded["stderr"] is None
        assert recorded["check"] is True


class TestGifsicleIntegration:
    """Integration tests that run the real gifsicle binary.

    These verify that gifsicle-bin provides a working gifsicle on PATH
    and that save_gif successfully optimizes GIFs by default.
    """

    def test_gifsicle_bin_provides_gifsicle(self):
        """gifsicle-bin puts a working gifsicle on PATH."""
        import shutil

        path = shutil.which("gifsicle")
        assert path is not None, (
            "gifsicle not found on PATH — gifsicle-bin may not be installed"
        )
        result = subprocess.run([path, "--version"], capture_output=True)
        assert result.returncode == 0

    def test_save_gif_optimizes_by_default(self, tmp_path):
        """save_gif with default gifsicle=True produces a valid, optimized GIF."""
        frames = [
            make_striped_frame((255, 0, 0), (0, 0, 255), (0, 128, 0)),
            make_frame("blue"),
            make_frame("green"),
        ]
        output = tmp_path / "test.gif"
        save_gif(frames, output)  # gifsicle=True by default

        assert output.exists()
        with Image.open(output) as gif:
            assert gif.is_animated
            assert gif.n_frames == 3

    def test_gifsicle_optimization_reduces_size(self, tmp_path):
        """gifsicle post-processing produces a smaller file than without."""
        frames = [
            make_striped_frame((255, 0, 0), (0, 0, 255), (0, 128, 0)),
            make_frame("blue"),
            make_frame("green"),
            make_frame("red"),
        ]
        optimized = tmp_path / "optimized.gif"
        unoptimized = tmp_path / "unoptimized.gif"
        save_gif(frames, optimized, gifsicle=True)
        save_gif(frames, unoptimized, gifsicle=False)

        assert optimized.stat().st_size <= unoptimized.stat().st_size

    def test_save_gif_works_without_gifsicle(self, monkeypatch, tmp_path):
        """GIF generation succeeds when gifsicle is not on PATH."""
        monkeypatch.setattr(
            "agent_log_gif.backends.gif.shutil.which", lambda name: None
        )
        frames = [
            make_striped_frame((255, 0, 0), (0, 0, 255), (0, 128, 0)),
            make_frame("blue"),
            make_frame("green"),
        ]
        output = tmp_path / "test.gif"
        save_gif(frames, output, gifsicle=True)  # enabled but not available

        assert output.exists()
        with Image.open(output) as gif:
            assert gif.is_animated
            assert gif.n_frames == 3


class TestRotateFrames:
    """Tests for _rotate_frames helper."""

    def test_zero_offset_is_identity(self):
        """loop_offset=0 returns frames unchanged."""
        frames = [make_frame("red", 100), make_frame("blue", 200)]
        result = _rotate_frames(frames, 0)
        assert len(result) == 2
        assert result[0][1] == 100
        assert result[1][1] == 200

    def test_100_offset_wraps_to_identity(self):
        """loop_offset=100 is equivalent to 0 (full wrap)."""
        frames = [make_frame("red", 100), make_frame("blue", 200)]
        result = _rotate_frames(frames, 100)
        assert len(result) == 2
        assert result[0][1] == 100
        assert result[1][1] == 200

    def test_50_offset_rotates_to_midpoint(self):
        """loop_offset=50 on 4 frames puts frame[2] first."""
        frames = [
            make_frame("red", 100),
            make_frame("green", 200),
            make_frame("blue", 300),
            make_frame("yellow", 400),
        ]
        result = _rotate_frames(frames, 50)
        assert len(result) == 4
        assert [d for _, d in result] == [300, 400, 100, 200]

    def test_preserves_frame_count(self):
        """Rotation never adds or drops frames."""
        frames = [make_frame("red"), make_frame("green"), make_frame("blue")]
        for offset in [0, 25, 33, 50, 75, 100]:
            result = _rotate_frames(frames, offset)
            assert len(result) == 3

    def test_single_frame(self):
        """Single frame is unchanged regardless of offset."""
        frames = [make_frame("red", 500)]
        result = _rotate_frames(frames, 50)
        assert len(result) == 1
        assert result[0][1] == 500


class TestLoopOffset:
    """Integration tests for loop_offset in save_gif."""

    def test_loop_offset_changes_first_frame(self, tmp_path):
        """loop_offset=50 on [red, blue] makes blue the first frame."""
        # Striped first frame so palette includes both colors
        frames = [
            make_striped_frame((255, 0, 0), (0, 0, 255)),
            make_frame("blue"),
        ]
        output = tmp_path / "test.gif"
        save_gif(frames, output, gifsicle=False, loop_offset=50)

        with Image.open(output) as gif:
            # Frame 0 should now be blue (was frame 1)
            rgb = gif.convert("RGB")
            colors = rgb.getcolors()
            assert len(colors) == 1
            assert colors[0][1] == (0, 0, 255)

    def test_loop_offset_preserves_frame_count(self, tmp_path):
        """loop_offset doesn't change number of frames."""
        frames = [
            make_striped_frame((255, 0, 0), (0, 0, 255), (0, 128, 0)),
            make_frame("blue"),
            make_frame("green"),
        ]
        output = tmp_path / "test.gif"
        save_gif(frames, output, gifsicle=False, loop_offset=33)

        with Image.open(output) as gif:
            assert gif.n_frames == 3

    def test_loop_offset_rotates_durations(self, tmp_path):
        """Frame durations rotate with the frames."""
        frames = [
            (make_striped_frame((255, 0, 0), (0, 0, 255))[0], 100),
            make_frame("blue", 300),
        ]
        output = tmp_path / "test.gif"
        save_gif(frames, output, gifsicle=False, loop_offset=50)

        with Image.open(output) as gif:
            durations = []
            for i in range(gif.n_frames):
                gif.seek(i)
                durations.append(gif.info.get("duration", 0))
            # Was [100, 300], rotated to [300, 100]
            assert durations == [300, 100]

    def test_loop_offset_zero_is_default(self, tmp_path):
        """loop_offset=0 produces identical output to no offset."""
        frames = [
            make_striped_frame((255, 0, 0), (0, 0, 255)),
            make_frame("blue"),
        ]
        out_default = tmp_path / "default.gif"
        out_zero = tmp_path / "zero.gif"
        save_gif(frames, out_default, gifsicle=False)
        save_gif(frames, out_zero, gifsicle=False, loop_offset=0)

        assert out_default.read_bytes() == out_zero.read_bytes()
