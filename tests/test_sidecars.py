"""Sidecar framework (WS3, design 1.2, addendum B-1/B-3): binding, write protocol, consumer rule, emitter registry."""
from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

from graph_builder.corpus import sidecars
from graph_builder.corpus.sidecars import EmitterOutput, SidecarError

ROOT = Path(__file__).resolve().parents[1]
FID = "f" + "2" * 16
FAKE_MODULE = "graph_builder.corpus._test_fake_sidecar_emitters"
CALLS: list[str] = []


def fake_rows(ctx):
    CALLS.append("rows")
    return EmitterOutput(rows=[{"schema_version": "fake-rows/1", "file_id": row["file_id"], "chunk_id": row["chunk_id"]}
                               for row in ctx.release["chunks"]], counts={"rows": len(ctx.release["chunks"])})


def fake_object(ctx):
    CALLS.append("object")
    return EmitterOutput(obj={"schema_version": "fake-object/1", "export_findings": ctx.export_findings is not None},
                         counts={"objects": 1})


def fake_pdf(ctx):
    path, reason = ctx.source_pdf(FID)
    return EmitterOutput(rows=[{"schema_version": "fake-rows/1", "file_id": FID, "chunk_id": None}],
                         inputs={"pdf": reason})


def fake_broken(ctx):
    raise RuntimeError("boom")


def fake_bad_row(ctx):
    return EmitterOutput(rows=[{"schema_version": "fake-rows/1", "file_id": "f" + "9" * 16, "chunk_id": None}])


def install_fake_module():
    module = types.ModuleType(FAKE_MODULE)
    for function in (fake_rows, fake_object, fake_pdf, fake_broken, fake_bad_row):
        setattr(module, function.__name__, function)
    sys.modules[FAKE_MODULE] = module


def write_release(folder: Path, identity: str = "identity-a", cost: str = "675,276 / 0",
                  pdf_sha256: str = "a" * 64) -> Path:
    """A minimal K1-shaped release folder with SHA256SUMS (enough for the sidecar framework)."""
    folder.mkdir(parents=True)
    groups = {
        "files": [{"doc_id": "d", "document_type": "daily_report", "file_id": FID, "sha256": pdf_sha256,
                   "original_name": "d.pdf", "page_count": 1, "license": {"id": "CC-BY-4.0", "url": ""}, "text": ""}],
        "pages": [{"file_id": FID, "page": 1, "page_id": f"{FID}:p1", "mode": "text", "status": "ok"}],
        "parents": [{"parent_id": f"{FID}:s1", "file_id": FID, "pages": [1], "type": "section"},
                    {"parent_id": f"{FID}:f1", "file_id": FID, "pages": [1], "type": "form"}],
        "tables": [],
        "forms": [{"form_id": f"{FID}:f1", "file_id": FID, "page": 1, "reference_text": "Well ID: X-1",
                   "fields": [{"key": "Well ID:", "value": "X-1"}, {"key": "Daily Cost / Mud ($):", "value": cost}]}],
        "chunks": [{"chunk_id": f"{FID}:s1:c0", "file_id": FID, "page": 1, "pages": [1], "regions": [],
                    "parent_id": f"{FID}:s1", "table_id": None, "form_id": None, "text": "Drilled ahead."},
                   {"chunk_id": f"{FID}:f1:c0", "file_id": FID, "page": 1, "pages": [1], "regions": [],
                    "parent_id": f"{FID}:f1", "table_id": None, "form_id": f"{FID}:f1",
                    "text": f"Well ID: X-1\nDaily Cost / Mud ($): {cost}"}],
    }
    for name, rows in groups.items():
        (folder / f"{name}.jsonl").write_text("".join(sidecars.dumps_row(r) for r in rows), encoding="utf-8", newline="\n")
    (folder / "manifest.json").write_text(json.dumps({"identity": identity, "schema_version": 1,
                                                      "corpus_fingerprint": "cf"}), encoding="utf-8")
    names = sorted(p.name for p in folder.iterdir() if p.is_file())
    (folder / "SHA256SUMS").write_text("".join(f"{hashlib.sha256((folder / n).read_bytes()).hexdigest()}  {n}\n"
                                               for n in names), encoding="utf-8", newline="\n")
    return folder


def tree_hashes(folder: Path) -> dict:
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


class SidecarCase(unittest.TestCase):
    def setUp(self):
        install_fake_module()
        CALLS.clear()
        self.tmp = Path(tempfile.mkdtemp(prefix="sidecars-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.release = write_release(self.tmp / "releases" / "20261130T000000Z-aaaaaaaaaaaa")
        self.out = self.tmp / "qa" / self.release.name
        self.schema = self.tmp / "fake-rows.schema.json"
        self.schema.write_text(json.dumps({
            "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "additionalProperties": False,
            "required": ["schema_version", "file_id", "chunk_id"],
            "properties": {"schema_version": {"const": "fake-rows/1"}, "file_id": {"type": "string"},
                           "chunk_id": {"type": ["string", "null"]}}}), encoding="utf-8")
        self.object_schema = self.tmp / "fake-object.schema.json"
        self.object_schema.write_text(json.dumps({"type": "object", "required": ["schema_version"]}), encoding="utf-8")

    def config(self, *extra: dict, required=("security_metadata",), security=True) -> Path:
        """A sidecars.json with a temp emitters dir: the real security emitter plus the given fake emitters."""
        emitters = self.tmp / f"emitters-{len(list(self.tmp.glob('emitters-*')))}"
        emitters.mkdir()
        if security:
            shutil.copy(ROOT / "configs/corpus/sidecar_emitters/security_metadata.json", emitters / "security_metadata.json")
        for spec in extra:
            (emitters / f"{spec['name']}.json").write_text(json.dumps(spec), encoding="utf-8")
        path = emitters / "sidecars.json.cfg"
        path.write_text(json.dumps({"schema_version": "sidecars-config/1", "emitters_dir": str(emitters),
                                    "required_emitters": list(required),
                                    "manifest_schema": "configs/corpus/sidecar_schemas/sidecars_manifest.schema.json"}),
                        encoding="utf-8")
        return path

    def fake_spec(self, name="fake_rows", function="fake_rows", order=20, fmt="jsonl", paths=("k1", "standalone"),
                  **changes) -> dict:
        spec = {"schema_version": "sidecar-emitter/1", "name": name, "file": f"{name}.{fmt}", "format": fmt,
                "row_schema_version": "fake-rows/1" if fmt == "jsonl" else "fake-object/1",
                "schema": str(self.schema if fmt == "jsonl" else self.object_schema),
                "callable": f"{FAKE_MODULE}:{function}", "config": None, "paths": list(paths), "order": order}
        spec.update(changes)
        return spec


class WriteAndBindTests(SidecarCase):
    def test_manifest_binds_the_release_and_lists_every_file(self):
        before = tree_hashes(self.release)
        result = sidecars.write_sidecars(self.release, self.out, config=self.config(self.fake_spec()))
        self.assertEqual(result["status"], "pass")
        manifest = json.loads((self.out / sidecars.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertEqual(manifest["release"], {
            "release_dir_name": self.release.name,
            "sha256sums_sha256": hashlib.sha256((self.release / "SHA256SUMS").read_bytes()).hexdigest(),
            "manifest_identity": "identity-a", "corpus_fingerprint": "cf", "manifest_schema_version": 1})
        self.assertEqual(sorted(manifest["files"]), ["fake_rows.jsonl", "security_metadata.jsonl"])
        for name, entry in manifest["files"].items():
            raw = (self.out / name).read_bytes()
            self.assertEqual(entry["sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(entry["rows"], len(raw.decode("utf-8").splitlines()))
        self.assertEqual(manifest["inputs"], {"export_findings": "not_evaluated: standalone run",
                                              "pdf_signals": "not_evaluated: no corpus"})
        self.assertEqual(tree_hashes(self.release), before, "the release must not change")
        self.assertFalse(list(self.out.glob(".sidecars-tmp-*")))
        security = [json.loads(line) for line in (self.out / "security_metadata.jsonl").read_text(encoding="utf-8").splitlines()]
        form = next(r for r in security if r["record_type"] == "form")
        self.assertEqual(form["sensitivity"], "confidential_financial")
        self.assertNotIn(b"675,276", (self.out / "security_metadata.jsonl").read_bytes())

    def test_second_run_is_byte_identical(self):
        config = self.config(self.fake_spec())
        sidecars.write_sidecars(self.release, self.out, config=config)
        first = tree_hashes(self.out)
        sidecars.write_sidecars(self.release, self.out, config=config)
        self.assertEqual(tree_hashes(self.out), first)

    def test_fake_emitter_is_written_and_its_configs_hashed(self):
        spec = self.fake_spec()
        config = self.config(spec)
        sidecars.write_sidecars(self.release, self.out, config=config)
        manifest = json.loads((self.out / sidecars.MANIFEST_NAME).read_text(encoding="utf-8"))
        keys = set(manifest["configs"])
        self.assertIn("fake_rows.json", keys)
        self.assertIn("sidecars.json.cfg", keys)
        self.assertIn("configs/corpus/access_control.json", keys)
        self.assertIn("configs/corpus/sidecar_schemas/security_metadata.schema.json", keys)
        self.assertEqual(manifest["counts"]["fake_rows"], {"rows": 2})
        # Repo files and files next to the config are named relatively; only the temp schema stays absolute.
        self.assertEqual([k for k in keys if Path(k).is_absolute()], [self.schema.resolve().as_posix()])

    def test_emitter_order_is_order_then_name(self):
        config = self.config(self.fake_spec("zz_object", "fake_object", order=5, fmt="json"),
                             self.fake_spec("aa_rows", "fake_rows", order=5))
        sidecars.write_sidecars(self.release, self.out, config=config)
        self.assertEqual(CALLS, ["rows", "object"])
        names = [e["spec"]["name"] for e in sidecars.load_config(config)["emitters"]]
        self.assertEqual(names, ["aa_rows", "zz_object", "security_metadata"])

    def test_paths_select_emitters_and_record_inputs(self):
        config = self.config(self.fake_spec("k1_only", "fake_object", fmt="json", paths=("k1",)))
        result = sidecars.write_sidecars(self.release, self.out, config=config)
        self.assertEqual(result["path"], "standalone")
        self.assertNotIn("k1_only.json", json.loads((self.out / sidecars.MANIFEST_NAME).read_text(encoding="utf-8"))["files"])
        result = sidecars.write_sidecars(self.release, self.out, config=config, export_findings={"export": "x"})
        manifest = json.loads((self.out / sidecars.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertEqual(result["path"], "k1")
        self.assertIn("k1_only.json", manifest["files"])
        self.assertIsNone(manifest["files"]["k1_only.json"]["rows"])
        self.assertEqual(manifest["inputs"]["export_findings"], "evaluated")

    def test_security_rows_equal_on_both_paths(self):
        config = self.config()
        sidecars.write_sidecars(self.release, self.out, config=config)
        standalone = (self.out / "security_metadata.jsonl").read_bytes()
        sidecars.write_sidecars(self.release, self.out, config=config, export_findings={}, path="k1")
        self.assertEqual((self.out / "security_metadata.jsonl").read_bytes(), standalone)

    def test_source_pdf_is_sha256_checked(self):
        corpus = self.tmp / "corpus"
        blob = corpus / "store" / "aa" / "aa" / ("a" * 64)
        blob.parent.mkdir(parents=True)
        blob.write_bytes(b"not the original pdf")
        config = self.config(self.fake_spec("pdf_probe", "fake_pdf"))
        sidecars.write_sidecars(self.release, self.out, config=config, corpus=corpus)
        manifest = json.loads((self.out / sidecars.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertEqual(manifest["inputs"]["pdf_signals"], f"not_evaluated: source sha256 mismatch {FID}")
        self.assertEqual(manifest["files"]["pdf_probe.jsonl"]["inputs"], {"pdf": f"not_evaluated: source sha256 mismatch {FID}"})

    def test_pdf_signals_evaluated_only_when_a_pdf_was_read(self):
        data = b"%PDF-1.4 stand-in source bytes"
        digest = hashlib.sha256(data).hexdigest()
        release = write_release(self.tmp / "releases" / "with-source", pdf_sha256=digest)
        corpus = self.tmp / "corpus-ok"
        blob = corpus / "store" / digest[:2] / digest[2:4] / digest
        blob.parent.mkdir(parents=True)
        blob.write_bytes(data)
        out = self.tmp / "qa" / release.name
        sidecars.write_sidecars(release, out, config=self.config(), corpus=corpus)
        manifest = json.loads((out / sidecars.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertEqual(manifest["inputs"]["pdf_signals"], "not_evaluated: no emitter read a PDF")
        sidecars.write_sidecars(release, out, config=self.config(self.fake_spec("pdf_probe", "fake_pdf")), corpus=corpus)
        manifest = json.loads((out / sidecars.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertEqual(manifest["inputs"]["pdf_signals"], "evaluated")
        self.assertEqual(manifest["files"]["pdf_probe.jsonl"]["inputs"], {"pdf": "evaluated"})


class ConsumerTests(SidecarCase):
    def test_valid_set_loads(self):
        sidecars.write_sidecars(self.release, self.out, config=self.config())
        ok, reason, manifest = sidecars.verify_sidecars(self.release, self.out)
        self.assertEqual((ok, reason), (True, "ok"))
        loaded = sidecars.load_verified_sidecars(self.release, self.out)
        rows = [json.loads(line) for line in (self.out / "security_metadata.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(loaded["files"]["security_metadata.jsonl"], rows)

    def test_tampered_byte_is_rejected(self):
        sidecars.write_sidecars(self.release, self.out, config=self.config())
        path = self.out / "security_metadata.jsonl"
        raw = bytearray(path.read_bytes())
        raw[raw.index(b"confidential_financial")] ^= 0x01
        path.write_bytes(bytes(raw))
        ok, reason, _ = sidecars.verify_sidecars(self.release, self.out)
        self.assertFalse(ok)
        self.assertIn("sha256 differs", reason)
        self.assertIsNone(sidecars.load_verified_sidecars(self.release, self.out))

    def test_manifest_of_another_release_is_rejected(self):
        sidecars.write_sidecars(self.release, self.out, config=self.config())
        other = write_release(self.tmp / "releases" / "other", identity="identity-b", cost="---")
        ok, reason, _ = sidecars.verify_sidecars(other, self.out)
        self.assertFalse(ok)
        self.assertIn("another release", reason)
        self.assertIsNone(sidecars.load_verified_sidecars(other, self.out))

    def test_data_file_without_manifest_is_never_used(self):
        sidecars.write_sidecars(self.release, self.out, config=self.config())
        (self.out / sidecars.MANIFEST_NAME).unlink()
        self.assertEqual(sidecars.verify_sidecars(self.release, self.out)[:2], (False, "no sidecar manifest"))

    def test_row_count_mismatch_is_rejected(self):
        sidecars.write_sidecars(self.release, self.out, config=self.config())
        manifest_path = self.out / sidecars.MANIFEST_NAME
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["files"]["security_metadata.jsonl"]["rows"] += 1
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        ok, reason, _ = sidecars.verify_sidecars(self.release, self.out)
        self.assertFalse(ok)
        self.assertIn("row count", reason)


class FailureTests(SidecarCase):
    def test_interrupted_replace_leaves_no_manifest_and_no_temp_folder(self):
        config = self.config(self.fake_spec())
        sidecars.write_sidecars(self.release, self.out, config=config)
        real_replace = os.replace
        calls = []

        def flaky(src, dst):
            calls.append(Path(dst).name)
            if len(calls) == 2:
                raise OSError("disk full")
            return real_replace(src, dst)

        with mock.patch("graph_builder.corpus.sidecars.os.replace", side_effect=flaky):
            with self.assertRaises(SidecarError) as caught:
                sidecars.write_sidecars(self.release, self.out, config=config)
        self.assertEqual(caught.exception.code, "write_failed")
        self.assertEqual(calls, ["security_metadata.jsonl", "fake_rows.jsonl"])
        self.assertFalse((self.out / sidecars.MANIFEST_NAME).exists())
        self.assertFalse(list(self.out.glob(".sidecars-tmp-*")))
        self.assertEqual(sidecars.verify_sidecars(self.release, self.out)[:2], (False, "no sidecar manifest"))

    def test_emitter_failure_withdraws_the_old_manifest_and_logs_one_line(self):
        sidecars.write_sidecars(self.release, self.out, config=self.config())
        self.assertTrue((self.out / sidecars.MANIFEST_NAME).exists())
        config = self.config(self.fake_spec("broken", "fake_broken"))
        with self.assertLogs("graph_builder.corpus.sidecars", level=logging.DEBUG) as logs:
            with self.assertRaises(SidecarError) as caught:
                sidecars.write_sidecars(self.release, self.out, config=config)
        self.assertEqual(caught.exception.code, "emitter_failed")
        self.assertEqual(logs.output, ["ERROR:graph_builder.corpus.sidecars:sidecars failed: emitter_failed"])
        self.assertNotIn("{", logs.output[0])
        self.assertFalse((self.out / sidecars.MANIFEST_NAME).exists())

    def test_cross_check_rejects_unknown_ids(self):
        with self.assertRaises(SidecarError) as caught:
            sidecars.write_sidecars(self.release, self.out, config=self.config(self.fake_spec("bad", "fake_bad_row")))
        self.assertEqual(caught.exception.code, "cross_check_failed")

    def test_row_schema_violation_is_fatal(self):
        spec = self.fake_spec("bad_version", "fake_rows", row_schema_version="fake-rows/2")
        with self.assertRaises(SidecarError) as caught:
            sidecars.write_sidecars(self.release, self.out, config=self.config(spec))
        self.assertEqual(caught.exception.code, "schema_invalid")

    def test_missing_required_emitter_is_fatal(self):
        with self.assertRaises(SidecarError) as caught:
            sidecars.write_sidecars(self.release, self.out, config=self.config(required=("security_metadata", "ghost")))
        self.assertEqual(caught.exception.code, "emitter_missing")
        with self.assertRaises(SidecarError):
            sidecars.write_sidecars(self.release, self.out, config=self.config(security=False))
        self.assertFalse(self.out.exists() and (self.out / sidecars.MANIFEST_NAME).exists())

    def test_required_emitter_must_run_on_every_path(self):
        spec = self.fake_spec("k1_only", "fake_rows", paths=("k1",))
        with self.assertRaises(SidecarError) as caught:
            sidecars.load_config(self.config(spec, required=("security_metadata", "k1_only")))
        self.assertEqual(caught.exception.code, "emitter_invalid")
        self.assertIn("required emitter", str(caught.exception))
        sidecars.load_config(self.config(spec))  # the same registration is fine when it is optional

    def test_broken_emitter_registration_is_fatal(self):
        cases = {
            "outside graph_builder.corpus": {"callable": "os.path:join"},
            "unknown key": {"surprise": 1},
            "bad format": {"format": "csv"},
            "missing schema file": {"schema": str(self.tmp / "nope.json")},
            "missing callable": {"callable": f"{FAKE_MODULE}:does_not_exist"},
            "file and format disagree": {"file": "fake_rows.json"},
        }
        for name, change in cases.items():
            with self.subTest(name):
                with self.assertRaises(SidecarError) as caught:
                    sidecars.load_config(self.config(self.fake_spec(**change)))
                self.assertEqual(caught.exception.code, "emitter_invalid")
        config = self.config()
        (config.parent / "broken.json").write_text("{not json", encoding="utf-8")
        with self.assertRaises(SidecarError) as caught:
            sidecars.load_config(config)
        self.assertEqual(caught.exception.code, "emitter_invalid")

    def test_bad_sidecar_config_is_fatal(self):
        bad = self.tmp / "bad-sidecars.json"
        bad.write_text(json.dumps({"schema_version": "sidecars-config/1", "access_rules": "x"}), encoding="utf-8")
        with self.assertRaises(SidecarError) as caught:
            sidecars.load_config(bad)
        self.assertEqual(caught.exception.code, "config_invalid")

    def test_out_dir_inside_a_release_is_refused(self):
        with self.assertRaises(SidecarError) as caught:
            sidecars.write_sidecars(self.release, self.release / "sidecars", config=self.config())
        self.assertEqual(str(caught.exception), "sidecar output must be outside K1 releases")
        self.assertIsInstance(caught.exception, ValueError)
        self.assertFalse((self.release / "sidecars").exists())
        other = write_release(self.tmp / "releases" / "other")
        with self.assertRaises(SidecarError):
            sidecars.write_sidecars(self.release, other, config=self.config())

    def test_tampered_release_is_refused(self):
        with (self.release / "chunks.jsonl").open("ab") as stream:
            stream.write(b"\n")
        with self.assertRaises(SidecarError) as caught:
            sidecars.write_sidecars(self.release, self.out, config=self.config())
        self.assertEqual(caught.exception.code, "release_checksum_mismatch")


class RepositoryConfigTests(unittest.TestCase):
    def test_repository_config_and_schemas_load(self):
        import jsonschema

        settings = sidecars.load_config(sidecars.DEFAULT_SIDECAR_CONFIG)
        self.assertIn("security_metadata", [e["spec"]["name"] for e in settings["emitters"]])
        for path in sorted((ROOT / "configs/corpus/sidecar_schemas").glob("*.schema.json")):
            jsonschema.Draft202012Validator.check_schema(json.loads(path.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
