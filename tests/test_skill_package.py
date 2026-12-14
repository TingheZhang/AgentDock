from __future__ import annotations
import json, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from check_note import validate

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "scripts" / "check_note.py"
CLIENT = ROOT / "tools" / "dual-memory-remote-pilot" / "outbox_client.py"
def run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-B", *args], cwd=ROOT, capture_output=True, text=True, check=False)

class NoteCheckTests(unittest.TestCase):
    def test_valid_unicode_frontmatter_and_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "note.md"
            p.write_text("---\ntitle: 测试\n---\n正文\n", encoding="utf-8")
            digest = __import__("hashlib").sha256(p.read_bytes()).hexdigest()
            got = run(str(CHECK), str(p), "--sha256", digest, "--json")
            self.assertEqual(got.returncode, 0, got.stderr)
            self.assertTrue(json.loads(got.stdout)["ok"])
            self.assertEqual(run(str(CHECK), str(p), "--sha256", "0" * 64, "--json").returncode, 2)
    def test_explicit_empty_hash_fails_closed_in_cli_and_validator(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "note.md"
            p.write_text("# note\\nbody\\n", encoding="utf-8")
            got = run(str(CHECK), str(p), "--sha256", "", "--json")
            self.assertEqual(got.returncode, 2)
            with self.assertRaises(ValueError):
                validate(p, "")

    def test_utf8_bom_is_parsed_without_changing_source_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bom.md"
            raw = b"\xef\xbb\xbf" + "---\ntitle: note\n---\n正文\n".encode("utf-8")
            p.write_bytes(raw)
            got = run(str(CHECK), str(p), "--sha256",
                      __import__("hashlib").sha256(raw).hexdigest(), "--json")
            self.assertEqual(got.returncode, 0, got.stderr)
            result = json.loads(got.stdout)
            self.assertTrue(result["ok"])
            self.assertEqual(result["sha256"], __import__("hashlib").sha256(raw).hexdigest())

    def test_frontmatter_accepts_dot_closer(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "dot.md"
            p.write_bytes(b"---\ntitle: note\n...\nbody\n")
            got = run(str(CHECK), str(p), "--json")
            self.assertEqual(got.returncode, 0, got.stderr)
            self.assertTrue(json.loads(got.stdout)["ok"])

    def test_invalid_utf8_replacement_character_and_utf16_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            cases = (("bad.md", b"# note\n\xff"),
                     ("replacement.md", "# note\n�\n".encode("utf-8")),
                     ("utf16.md", "# note\n".encode("utf-16le")))
            for name, payload in cases:
                p = Path(tmp) / name; p.write_bytes(payload)
                got = run(str(CHECK), str(p), "--json")
                self.assertEqual(got.returncode, 2, name)
                self.assertFalse(json.loads(got.stdout)["ok"])
    def test_empty_and_metadata_only_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            cases = (("empty.md", b""),
                     ("meta.md", b"---\ntitle: x\n---\n \n"),
                     ("bom-meta.md", b"\xef\xbb\xbf---\ntitle: x\n---\n"))
            for name, payload in cases:
                p = Path(tmp) / name; p.write_bytes(payload)
                got = run(str(CHECK), str(p), "--json")
                self.assertEqual(got.returncode, 2); self.assertFalse(json.loads(got.stdout)["ok"])

class SkillPackageTests(unittest.TestCase):
    def test_referenced_skill_files_exist(self):
        files = [ROOT / "SKILL.md", *sorted((ROOT / "references").glob("*.md"))]
        links = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]*)?\)")
        for source in files:
            for target in links.findall(source.read_text(encoding="utf-8")):
                if target.startswith(("https://", "http://")):
                    continue
                self.assertTrue((source.parent / target).resolve().is_file(), f"{source.name}: {target}")
    def test_documented_install_layout_contains_handoff_client(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "platform-core-ops"; dest.mkdir()
            shutil.copy2(ROOT / "SKILL.md", dest / "SKILL.md")
            shutil.copytree(ROOT / "references", dest / "references")
            shutil.copytree(ROOT / "scripts", dest / "scripts")
            shutil.copy2(CLIENT, dest / "scripts" / "outbox_client.py")
            self.assertTrue((dest / "references" / "project-context.md").is_file())
            self.assertTrue((dest / "scripts" / "check_note.py").is_file())
            got = subprocess.run([sys.executable, "-B", str(dest / "scripts" / "outbox_client.py"), "--help"],
                                 cwd=dest, capture_output=True, text=True, check=False)
            self.assertEqual(got.returncode, 0, got.stderr)
            self.assertIn("enqueue", got.stdout); self.assertIn("status", got.stdout)
if __name__ == "__main__":
    unittest.main()
