import sqlite3
import json
import os
import subprocess
import sys
import struct
import tempfile
import unittest
import zlib
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import numpy as np

import c2f
import sut2abr as abr


class ConversionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "画笔 #1%.sut"
        db = sqlite3.connect(str(self.source))
        try:
            db.executescript("""
                CREATE TABLE Node(NodeName, NodeVariantID);
                INSERT INTO Node VALUES ('笔🎨', 2);
                CREATE TABLE Variant(_PW_ID, VariantID, BrushSize);
                INSERT INTO Variant VALUES (1, 1, 10), (2, 2, 30);
                CREATE TABLE "quoted""name"(id);
            """)
        finally:
            db.close()

    def test_unicode_and_variant_selection(self):
        self.assertIn('quoted"name', abr.sut_tables(self.source))
        brushes = abr.build_brushes([self.source])
        self.assertEqual(brushes[0][2]["diameter"], 30)
        output = self.root / "pack.abr"
        abr.write_abr(brushes, output)
        raw = output.read_bytes()
        self.assertTrue(raw.startswith(b'\0\6\0\2' + b'8BIMsamp'))
        self.assertIn(struct.pack(">I", 4) + "笔🎨\0".encode("utf-16-be"), raw)
        self.assertIn("_texture", brushes[0][2])

    def make_group(self):
        group = self.root / "笔刷组 #2%.sutg"
        with closing(sqlite3.connect(group)) as db, db:
            db.executescript("""
                CREATE TABLE Node(_PW_ID, NodeUuid, NodeName, NodeVariantID, NodeFirstChildUuid, NodeNextUuid);
                CREATE TABLE Manager(RootUuid);
                INSERT INTO Manager VALUES ('root');
                INSERT INTO Node VALUES (1, 'second', '第二🎨', 2, NULL, NULL),
                    (2, 'root', 'Group', NULL, 'first', NULL),
                    (3, 'first', '第一', 1, NULL, 'second');
                CREATE TABLE Variant(_PW_ID, VariantID, BrushSize);
                INSERT INTO Variant VALUES (1, 2, 30), (2, 1, 10);
            """)
        return group

    def test_group_order_and_atomic_output(self):
        group = self.make_group()
        brushes = abr.build_brushes([group])
        self.assertEqual([(name, p["diameter"]) for name, _, p in brushes], [("第一", 10), ("第二🎨", 30)])
        output = self.root / "group.abr"
        abr.write_abr(brushes, output)
        raw = output.read_bytes()
        self.assertLess(raw.index("第一\0".encode("utf-16-be")), raw.index("第二🎨\0".encode("utf-16-be")))
        with patch.object(abr.os, "replace", side_effect=OSError("busy")):
            with self.assertRaises(OSError):
                abr.write_abr(brushes, output)
        self.assertEqual(output.read_bytes(), raw)
        self.assertEqual(set(self.root.iterdir()), {self.source, group, output})

    def test_group_extract_and_mixed_folder(self):
        group = self.make_group()
        fake_dir = self.root / "not-a-file.sutg"
        fake_dir.mkdir()
        files = abr.sut_files(self.root)
        self.assertEqual(set(map(Path, files)), {self.source, group})
        self.assertEqual(len(abr.build_brushes(files)), 3)
        extracted = self.root / "extracted"
        abr.extract_files(group, extracted)
        meta = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(extracted.glob("*.json"))]
        self.assertEqual([m["name"] for m in meta], ["第一", "第二🎨"])

    def test_empty_group_does_not_create_output(self):
        group = self.make_group()
        with closing(sqlite3.connect(group)) as db, db:
            db.execute("DELETE FROM Variant")
        with self.assertRaises(ValueError):
            abr.build_brushes([group])
        self.assertEqual(set(self.root.iterdir()), {self.source, group})

    def test_cli_single_and_group(self):
        group = self.make_group()
        exe = os.environ.get("SUT2ABR_BINARY")
        command = [str(Path(exe).resolve())] if exe else [sys.executable, str(Path(abr.__file__).resolve())]
        for source, names in [(self.source, ["笔🎨"]), (group, ["第一", "第二🎨"])]:
            output = source.with_suffix(".abr")
            result = subprocess.run(command + ["convert", str(source), str(output)],
                                    text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            raw = output.read_bytes()
            self.assertTrue(raw.startswith(b"\0\6\0\2" + b"8BIMsamp"))
            list_header = raw.index(b"BrshVlLs")
            self.assertEqual(struct.unpack_from(">I", raw, list_header + 8)[0], len(names))
            offsets = [raw.index((name + "\0").encode("utf-16-be")) for name in names]
            self.assertEqual(offsets, sorted(offsets))
        result = subprocess.run(command + ["convert", str(group), str(group)],
                                text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=90)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(abr.read_suts(group)), 2)

    def test_failed_replacement_preserves_output(self):
        output = self.root / "pack.abr"
        output.write_bytes(b"original")
        with patch.object(abr.os, "replace", side_effect=OSError("busy")):
            with self.assertRaises(OSError):
                abr.write_abr(abr.build_brushes([self.source]), output)
        self.assertEqual(output.read_bytes(), b"original")
        self.assertEqual(set(self.root.iterdir()), {self.source, output})

    def test_empty_input_and_same_path(self):
        with self.assertRaises(ValueError):
            abr.write_abr([], self.source)
        with patch.object(abr.sys, "argv", ["sut2abr", "convert", str(self.source), str(self.source)]):
            with self.assertRaises(ValueError):
                abr.main()
        self.assertEqual(abr.sut_tables(self.source)["Variant"]["rows"], 2)

    def test_dual_geometry_preserves_independent_rotation_and_flips(self):
        params = abr.map_params({
            "UseDualBrush": 1, "BrushUseSpray": 1, "BrushRotationInSpray": 20,
            "DualUseSpray": 1, "DualRotation": 300, "DualSize": 0,
            "BrushPatternReverseHorizontal": 1, "DualSprayDensity": 30,
        })
        self.assertEqual(params["angle"], 20)
        self.assertEqual(params["dual"]["angle"], -60)
        self.assertEqual(params["dual"]["count"], 16)
        self.assertIn(abr.k("flipX") + abr.B(True), abr.preset_desc("x", "sample", params))
        with self.assertRaises(ValueError):
            abr.map_params({"BrushSize": float("inf")})

    def test_rle_limit_and_repeated_runs(self):
        wide = np.arange(65536, dtype=np.uint8).reshape(1, -1)
        self.assertEqual(abr.encode_pixels(wide), (wide.tobytes(), 0))
        self.assertEqual(abr.encode_pixels(np.zeros((1, 128), dtype=np.uint8)), (b"\0\2\x81\0", 1))

    def test_block_cursor_must_advance(self):
        for size in (0, 8, 10000):
            with self.assertRaises(ValueError):
                c2f.parse_blocks(struct.pack(">II", size, 0) + c2f.BEGIN)

    def test_overflow_page_cycle(self):
        page = struct.pack(">I", 1) + bytes(1020)
        pages = c2f.Pages(page, 1, 1024)
        total = 100000
        local = ((1024 - 12) * 32 // 255) - 23
        candidate = local + ((total - local) % 1020)
        offset = candidate if candidate <= 989 else local
        _, complete = c2f.cell_payload(pages, bytes(offset) + page[:4], 0, total)
        self.assertFalse(complete)

    def test_tile_channels_and_truncation(self):
        pixels = b"\xff" * c2f.TILE_PIXELS + bytes([1, 2, 3, 0]) * c2f.TILE_PIXELS
        tile = c2f.decode_tile(zlib.compress(pixels), True)
        self.assertEqual(tile.getpixel((0, 0)), (3, 2, 1, 255))
        with self.assertRaises(ValueError):
            c2f.decode_tile(zlib.compress(b"short"), False)


if __name__ == "__main__":
    unittest.main()
