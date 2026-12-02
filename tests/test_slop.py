"""Tests for the AI-slop detector (aperio.slop).

Every rule has a should-flag and a should-pass case. No CLI command
is wired up in this chunk, so these tests exercise the module API
only. No test executes scanned content.
"""

import tempfile
import unittest
from pathlib import Path

from aperio.slop import (
    band_for,
    format_report,
    load_palette,
    parse_tokens,
    scan,
    scan_text,
)


def _categories(findings):
    return {finding["category"] for finding in findings}


class SlopBandTests(unittest.TestCase):
    def test_band_thresholds(self) -> None:
        self.assertEqual(band_for(0), ("CLEAN", "no action suggested by this scanner alone"))
        self.assertEqual(band_for(20)[0], "CLEAN")
        self.assertEqual(band_for(21)[0], "REVIEW")
        self.assertEqual(band_for(50)[0], "REVIEW")
        self.assertEqual(band_for(51)[0], "REWORK")
        self.assertEqual(band_for(75)[0], "REWORK")


class SlopTextTests(unittest.TestCase):
    def test_clean_text_has_no_findings(self) -> None:
        findings = scan_text("Design and print services, press-ready files, no rework.")
        self.assertEqual(findings, [])

    def test_sl1_shimmer_placeholder_is_flagged(self) -> None:
        findings = scan_text('<div class="skeleton shimmer"></div>')
        self.assertIn("SL1", _categories(findings))

    def test_sl1_solid_block_placeholder_passes(self) -> None:
        findings = scan_text('<div class="placeholder-block" style="background:#e5e7eb"></div>')
        self.assertNotIn("SL1", _categories(findings))
        self.assertEqual(findings, [])

    def test_sl2_default_purple_blue_gradient_is_flagged(self) -> None:
        findings = scan_text("background: linear-gradient(135deg, #8b5cf6, #3b82f6);")
        self.assertIn("SL2", _categories(findings))

    def test_sl2_neutral_gradient_passes(self) -> None:
        findings = scan_text("background: linear-gradient(180deg, #ffffff, #f5f5f7);")
        self.assertNotIn("SL2", _categories(findings))
        self.assertEqual(findings, [])

    def test_sl3_emoji_is_flagged(self) -> None:
        # The flagged case uses a rocket emoji in the text below.
        flagged = scan_text("Launch day is here! \U0001f680")
        self.assertIn("SL3", _categories(flagged))

    def test_sl3_plain_text_and_svg_pass(self) -> None:
        findings = scan_text("Get started today.")
        self.assertEqual(findings, [])
        passing = scan_text('<svg viewBox="0 0 24 24"><path d="M12 2 L12 22"/></svg>')
        self.assertNotIn("SL3", _categories(passing))

    def test_sl4_lorem_is_flagged(self) -> None:
        findings = scan_text("Lorem ipsum dolor sit amet, consectetur adipiscing elit.")
        self.assertIn("SL4", _categories(findings))

    def test_sl4_real_copy_and_input_placeholder_pass(self) -> None:
        findings = scan_text("Design and print services, press-ready files, no rework.")
        self.assertNotIn("SL4", _categories(findings))
        findings = scan_text('<input placeholder="Search our work">')
        self.assertNotIn("SL4", _categories(findings))
        self.assertEqual(findings, [])

    def test_sl5_invented_stat_phrasing_is_flagged(self) -> None:
        text = "Award-winning designer trusted by 10000 clients with 99% satisfaction."
        findings = scan_text(text)
        self.assertIn("SL5", _categories(findings))

    def test_sl5_plain_experience_statement_passes(self) -> None:
        findings = scan_text("With 15+ years of experience, we deliver press-ready files.")
        self.assertNotIn("SL5", _categories(findings))
        self.assertEqual(findings, [])

    def test_sl6_off_palette_is_flagged_when_palette_supplied(self) -> None:
        palette = {"#ffffff", "#0a84ff"}
        findings = scan_text("color: #ff00ff;", palette=palette)
        self.assertIn("SL6", _categories(findings))

    def test_sl6_on_palette_passes(self) -> None:
        palette = {"#ffffff", "#0a84ff"}
        findings = scan_text("color: #0A84FF; background: #ffffff;", palette=palette)
        self.assertNotIn("SL6", _categories(findings))
        self.assertEqual(findings, [])

    def test_sl6_no_palette_means_no_off_palette_findings(self) -> None:
        findings = scan_text("color: #ff00ff; background: #123456;")
        self.assertNotIn("SL6", _categories(findings))

    def test_sl7_repeated_generic_copy_is_flagged(self) -> None:
        text = "\n".join(["We create amazing experiences."] * 3)
        findings = scan_text(text)
        self.assertIn("SL7", _categories(findings))

    def test_sl7_single_generic_phrase_passes(self) -> None:
        findings = scan_text("We create amazing experiences for one launch page.")
        self.assertNotIn("SL7", _categories(findings))

    def test_banned_phrase_is_flagged(self) -> None:
        findings = scan_text("Synergy drives our process.", banned_phrases=["synergy"])
        self.assertIn("BAN1", _categories(findings))

    def test_banned_phrase_absent_passes(self) -> None:
        findings = scan_text("We deliver press-ready files.", banned_phrases=["synergy"])
        self.assertNotIn("BAN1", _categories(findings))
        self.assertEqual(findings, [])


class SlopPaletteTests(unittest.TestCase):
    def test_parse_tokens_expands_short_hex_and_deduplicates(self) -> None:
        tokens = parse_tokens('{"primary": "#0A84FF", "bg": "#fff", "other": "red"}')
        self.assertEqual(tokens, {"#0a84ff", "#ffffff"})

    def test_parse_tokens_ignores_non_hex_text(self) -> None:
        self.assertEqual(parse_tokens("no colours here"), set())

    def test_load_palette_from_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tokens.json"
            path.write_text('{"primary": "#0a84ff", "bg": "#ffffff"}', encoding="utf-8")
            self.assertEqual(load_palette(path), {"#0a84ff", "#ffffff"})

    def test_load_palette_missing_file_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            load_palette(Path("/nonexistent-aperio-palette.json"))


class SlopScanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "output"
        self.root.mkdir(parents=True)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def write(self, name: str, content: str) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_clean_directory_is_clean(self) -> None:
        self.write("index.html", "<h1>Design and print</h1><p>Press-ready files.</p>\n")
        report = scan(self.root)
        self.assertEqual(report["risk_assessment"]["severity"], "CLEAN")
        self.assertEqual(report["risk_assessment"]["score"], 0)
        self.assertEqual(report["findings"], [])

    def test_combined_findings_reach_rework_band(self) -> None:
        self.write(
            "index.html",
            "Lorem ipsum dolor sit amet.\n"
            "Award-winning design studio.\n"
            '<div class="skeleton shimmer"></div>\n',
        )
        report = scan(self.root)
        # SL4 HIGH 25 + SL5 HIGH 25 + SL1 MEDIUM 10 = 60 = REWORK.
        self.assertEqual(report["risk_assessment"]["score"], 60)
        self.assertEqual(report["risk_assessment"]["severity"], "REWORK")
        self.assertIn("SL4", _categories(report["findings"]))

    def test_repeated_generic_copy_across_files_is_flagged(self) -> None:
        self.write("a.html", "<p>We create amazing experiences.</p>\n")
        self.write("b.html", "<p>We create amazing experiences.</p>\n")
        self.write("c.html", "<p>We create amazing experiences.</p>\n")
        report = scan(self.root)
        self.assertIn("SL7", _categories(report["findings"]))

    def test_non_design_files_are_not_scanned(self) -> None:
        self.write("helper.py", "text = 'Launch day! \U0001f680'\n")
        report = scan(self.root)
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["files"], [])

    def test_scan_is_deterministic(self) -> None:
        self.write("index.html", "Lorem ipsum dolor sit amet.\n")
        first = scan(self.root)
        second = scan(self.root)
        self.assertEqual(first["findings"], second["findings"])
        self.assertEqual(first["risk_assessment"], second["risk_assessment"])

    def test_missing_path_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            scan(self.root / "missing")

    def test_format_report_clean_and_flagged(self) -> None:
        self.write("index.html", "<p>Press-ready files.</p>\n")
        clean = format_report(scan(self.root))
        self.assertIn("CLEAN", clean)
        self.assertIn("findings: none", clean)
        self.write("index.html", "Lorem ipsum dolor sit amet.\n")
        flagged = format_report(scan(self.root))
        self.assertIn("REVIEW", flagged)
        self.assertIn("SL4", flagged)


if __name__ == "__main__":
    unittest.main()
