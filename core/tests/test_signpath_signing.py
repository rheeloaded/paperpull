"""Windows releases are signed by SignPath Foundation, and only on a tag.

The release workflow (build-windows.yml) signs with the production policy,
fails closed until production signing is switched on, sends SignPath only
PaperPull.exe and the finished installer, and checks the signer, the
timestamp and every packaged copy before anything is uploaded or
checksummed. The test workflow (signpath-test.yml) runs the same scripts in
the same order with the self-signed test certificate, never on a tag and
never under a release file's name. The installer's SignPath configuration
carries Inno Setup's padding for each length of version text, made by
packaging/signpath/installer_config.py rather than counted by hand.

The workflows are read as text, as the other workflow tests read them,
since the Python that runs this suite may have no YAML parser.
"""
import base64
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SIGNPATH = REPO / "packaging" / "signpath"
WORKFLOWS = REPO / ".github" / "workflows"
RELEASE = WORKFLOWS / "build-windows.yml"
TEST = WORKFLOWS / "signpath-test.yml"
MODULE = SIGNPATH / "PaperPullSigning.psm1"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def cfg():
    return _load("installer_config", SIGNPATH / "installer_config.py")


# -- the installer configurations ----------------------------------------------

# What the trial of 2026-12-05 sent SignPath (run 47482993259), counted by
# hand then, for the name and company, which do not depend on the version.
TRIAL_NAME = "PaperPull" + "&#x20;" * 51
TRIAL_COMPANY = "TNE Enterprises LLC" + "&#x20;" * 41

# What the 0.73.0 release's installer says, read from the published
# PaperPull-0.73.0-setup.exe. Its product version is "0.73.0" and 44
# spaces, and the update check of every installed copy compares the
# trimmed product version with the release's own version, 0.73.0. The
# trial's "0.73.0.0" would have failed that comparison on every update.
RELEASED_073_PRODUCT_VERSION = "0.73.0" + " " * 44


def _attributes(xml: str) -> dict:
    return dict(re.findall(r'(product-name|company-name|product-version|file-version)="([^"]*)"', xml))


def test_the_configuration_for_0_73_0_keeps_what_the_trial_and_the_release_proved(cfg):
    have = _attributes(cfg.config_xml(6))
    assert have["product-name"] == TRIAL_NAME and have["company-name"] == TRIAL_COMPANY
    assert have["product-version"] == "${version}" + "&#x20;" * 44
    assert have["file-version"] == "${version}.0" + "&#x20;" * 12
    assert cfg.expect("0.73.0")["ProductVersion"] == RELEASED_073_PRODUCT_VERSION
    assert cfg.slug("0.73.0") == "installer-len6"


@pytest.mark.parametrize("version", ["1.0.0", "0.74.0", "0.100.0", "0.73.12", "10.10.10", "0.100.100"])
def test_every_supported_length_gets_its_own_exact_padding(cfg, version):
    want = cfg.expect(version)
    assert want["ProductVersion"].rstrip() == version and len(want["ProductVersion"]) == cfg.PRODUCT_VERSION_SLOT
    assert want["FileVersion"].rstrip() == version + ".0" and len(want["FileVersion"]) == cfg.FILE_VERSION_SLOT
    assert want["ProductName"].rstrip() == "PaperPull" and want["CompanyName"].rstrip() == "TNE Enterprises LLC"
    # The file SignPath holds, with the version put in as SignPath does,
    # says exactly what the installer will say.
    xml = cfg.path_for(len(version)).read_text(encoding="utf-8")
    assert cfg.slug(version) == cfg.path_for(len(version)).stem
    have = {k: v.replace("&#x20;", " ").replace("${version}", version) for k, v in _attributes(xml).items()}
    assert have == {"product-name": want["ProductName"], "company-name": want["CompanyName"],
                    "product-version": want["ProductVersion"], "file-version": want["FileVersion"]}
    # Another length's configuration never fits.
    for other in cfg.LENGTHS:
        if other != len(version):
            a = _attributes(cfg.config_xml(other))
            assert a["product-version"].replace("&#x20;", " ").replace("${version}", version) != want["ProductVersion"]
            assert a["file-version"].replace("&#x20;", " ").replace("${version}", version) != want["FileVersion"]


def test_a_version_no_configuration_fits_stops_before_signing(cfg):
    for bad in ("0.73.0.0", "v0.73.0", "0.73.0 ", "0.73", "0.74.0-beta.1", "10000.1.1"):
        with pytest.raises(SystemExit):
            cfg.slug(bad)
    with pytest.raises(SystemExit) as stop:
        cfg.slug("10.100.100")      # 10 characters
    assert "installer-len10" in str(stop.value)


def test_the_committed_configurations_are_what_the_module_makes(cfg, capsys):
    assert cfg.main(["check"]) == 0, capsys.readouterr().out
    names = sorted(p.name for p in SIGNPATH.glob("*.xml"))
    assert names == sorted(["launcher.xml"] + ["installer-len%d.xml" % n for n in cfg.LENGTHS])
    for n in cfg.LENGTHS:
        text = cfg.path_for(n).read_text(encoding="utf-8")
        assert text.count("<pe-file ") == 1 and 'path="PaperPull-setup.exe"' in text
        assert '<parameter name="version" required="true" />' in text


def test_the_launcher_configuration_names_only_paperpull_exe():
    text = (SIGNPATH / "launcher.xml").read_text(encoding="utf-8")
    assert re.findall(r'<pe-file path="([^"]+)"', text) == ["PaperPull.exe"]
    assert 'product-name="PaperPull"' in text and 'company-name="TNE Enterprises LLC"' in text
    assert 'product-version="${version}"' in text and 'file-version="${version}.0"' in text


def test_the_launcher_and_the_installer_say_the_release_s_own_version():
    """The update check compares an installer's trimmed product version with
    the release's version, 0.74.0, so neither program may say 0.74.0.0
    there. The four-part form is their file version."""
    sys.path.insert(0, str(REPO / "packaging"))
    import msix
    cs = msix.LAUNCHER_CS
    assert '[assembly: AssemblyInformationalVersion("__PAPERPULL_PRODUCT_VERSION__")]' in cs
    assert '[assembly: AssemblyFileVersion("__PAPERPULL_FILE_VERSION__")]' in cs
    src = (REPO / "packaging" / "msix.py").read_text(encoding="utf-8")
    assert '.replace("__PAPERPULL_PRODUCT_VERSION__", product_version)' in src
    iss = (REPO / "packaging" / "build_windows.py").read_text(encoding="utf-8")
    assert "VersionInfoProductTextVersion=%(ver)s" in iss
    assert "VersionInfoVersion=%(pe_ver)s" in iss
    updater = (REPO / "gui" / "updater.py").read_text(encoding="utf-8")
    assert "$product.Trim() -ceq $version" in updater


# -- the two workflows ---------------------------------------------------------

def _steps(path: Path, job: str) -> list:
    """[(name or uses, its lines)] of one job, in order."""
    text = path.read_text(encoding="utf-8")
    body = text.split("\n  %s:\n" % job, 1)[1]
    body = re.split(r"\n  [a-z][\w-]*:\n", body, 1)[0]
    steps, cur = [], None
    for line in body.splitlines():
        m = re.match(r"      - (?:name: (.+)|uses: (.+))$", line)
        if m:
            cur = [m.group(1) or m.group(2), []]
            steps.append(cur)
        elif cur and (line.startswith("        ") or not line.strip()):
            cur[1].append(line)
        else:
            cur = None
    return [(n, "\n".join(lines)) for n, lines in steps]


def _triggers(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    return text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]


def test_the_release_workflow_runs_only_on_a_tag_push_with_production_signing():
    text = RELEASE.read_text(encoding="utf-8")
    assert re.fullmatch(r'\s*push:\n\s+tags: \["v\*"\]\s*', _triggers(RELEASE)), _triggers(RELEASE)
    assert "workflow_dispatch" not in text
    assert "environment: release" in text
    assert "signing-policy-slug: release-signing" in text and "test-signing" not in text
    assert "SIGNPATH_TEST" not in text and "secrets.SIGNPATH_API_TOKEN" in text
    for gone in ("azure/", "ARTIFACT_SIGNING", "AZURE_", "id-token: write", "codesigning.azure"):
        assert gone not in text, gone
    steps = _steps(RELEASE, "build")
    first, gate = steps[0]
    assert first == "Refuse to build a release without production signing"
    assert "vars.SIGNPATH_RELEASE_SIGNING" in gate and "-cne 'true'" in gate
    assert "secrets.SIGNPATH_API_TOKEN != ''" in gate
    assert "EXPECTED_SUBJECT" in gate and "EXPECTED_ISSUER" in gate
    assert "MODE: production" in text


def test_the_test_workflow_never_touches_a_tag_or_the_release():
    text = TEST.read_text(encoding="utf-8")
    trig = _triggers(TEST)
    assert "tags" not in trig and "branches:" in trig
    assert "environment:" not in text
    assert "release-signing" not in text and "secrets.SIGNPATH_API_TOKEN" not in text
    assert "secrets.SIGNPATH_TEST_API_TOKEN" in text and "signing-policy-slug: test-signing" in text
    assert re.search(r"^name: (.+)$", text, re.M).group(1) not in ("Windows package", "macOS package")
    names = re.findall(r"^\s+name: ([\w.-]+)$", text, re.M)
    assert names and not any(n.startswith("PaperPull") for n in names), names
    assert "retention-days: 1" in text
    for job in ("installer-metadata", "sign-packages"):
        assert "!startsWith(github.ref, 'refs/tags/')" in text.split("\n  %s:\n" % job, 1)[1].split("steps:", 1)[0]
    assert "MODE: test" in text


SHARED = ["Stage the package", "Check the stage", "Upload the launcher for SignPath",
          "Sign the launcher", "Put the signed launcher in the stage",
          "Build the zip, installer and MSIX from the stage", "Check the installer before signing",
          "Upload the installer for SignPath", "Sign the installer",
          "Verify the signed packages and launch them"]


def test_both_workflows_sign_by_the_same_steps_in_the_same_order():
    release = dict(_steps(RELEASE, "build"))
    test = dict(_steps(TEST, "sign-packages"))
    assert [n for n in release if n in SHARED] == SHARED
    assert [n for n in test if n in SHARED] == SHARED
    for name in SHARED:
        a, b = release[name], test[name]
        for mode_part in ("release-signing", "test-signing", "SIGNPATH_API_TOKEN", "SIGNPATH_TEST_API_TOKEN",
                          "signpath-release-", "signpath-test-", "EXPECTED_SUBJECT", "EXPECTED_ISSUER",
                          "EXPECTED_THUMBPRINT", "wait-for-completion-timeout"):
            a = re.sub(r".*%s.*\n?" % re.escape(mode_part), "", a)
            b = re.sub(r".*%s.*\n?" % re.escape(mode_part), "", b)
        a = a.replace(" -Tag $env:GITHUB_REF_NAME", "")
        assert a.strip() == b.strip(), name


def test_signpath_gets_only_the_launcher_and_the_installer():
    for path, job in ((RELEASE, "build"), (TEST, "sign-packages")):
        steps = _steps(path, job)
        signs = [body for n, body in steps if n in ("Sign the launcher", "Sign the installer")]
        assert len(signs) == 2, path.name
        assert "artifact-configuration-slug: launcher" in signs[0]
        assert "artifact-configuration-slug: ${{ steps.stage.outputs.installer-configuration }}" in signs[1]
        uploads = {n: body for n, body in steps if n.startswith("Upload the") and "for SignPath" in n}
        assert [re.search(r"path: (.+)", b).group(1) for b in uploads.values()] == [
            "dist/PaperPull/PaperPull.exe", "signpath-input/installer/PaperPull-setup.exe"]
        text = path.read_text(encoding="utf-8")
        assert text.count("github-action-submit-signing-request@") == 2
        assert "python-files" not in "".join(signs) and "to-sign" not in text


def test_nothing_ships_or_is_checksummed_before_every_check():
    names = [n for n, _ in _steps(RELEASE, "build")]
    verify = names.index("Verify the signed packages and launch them")
    msix = names.index("Prove the MSIX installs and runs")
    sums = names.index("Checksums")
    shipped = [i for i, n in enumerate(names) if n.startswith("Upload the") and "SignPath" not in n]
    assert len(shipped) == 3
    assert verify < msix < sums < min(shipped)
    assert names.index("Sign the installer") < verify
    assert names.index("Put the signed launcher in the stage") < names.index(
        "Build the zip, installer and MSIX from the stage")
    msix_body = dict(_steps(RELEASE, "build"))["Prove the MSIX installs and runs"]
    assert "Assert-SameFile" in msix_body and "Assert-UpstreamFiles" in msix_body


def test_the_release_picker_and_the_test_workflow_cannot_meet():
    import importlib
    sys.path.insert(0, str(REPO / "tools"))
    rr = importlib.import_module("release_runs")
    name = re.search(r"^name: (.+)$", TEST.read_text(encoding="utf-8"), re.M).group(1)
    assert name not in rr.PACKAGES + (rr.TESTS,)
    run = {"databaseId": 1, "name": "Windows package", "headSha": "a" * 40, "headBranch": "v1.0.0",
           "event": "workflow_dispatch", "status": "completed", "conclusion": "success"}
    assert rr.pick([run], "Windows package", "a" * 40, "v1.0.0")[0] == "stop"


def test_the_store_identity_and_the_mac_workflow_stay():
    """The Store identity comes from the repository's variables, as before."""
    text = RELEASE.read_text(encoding="utf-8")
    for var in ("MSIX_IDENTITY_NAME", "MSIX_PUBLISHER", "MSIX_PUBLISHER_DISPLAY", "MSIX_DISPLAY_NAME"):
        assert "%s: ${{ vars.%s }}" % (var, var) in text
    assert "--package-only --installer --msix" in text
    mac = (WORKFLOWS / "build-macos.yml").read_text(encoding="utf-8")
    assert "signpath" not in mac.lower()


# -- the PowerShell checks, on real files --------------------------------------

needs_windows = pytest.mark.skipif(os.name != "nt", reason="Authenticode is read on Windows")


def _ps(script: str, cwd: Path = REPO) -> tuple:
    body = ("$ProgressPreference = 'SilentlyContinue'\n$ErrorActionPreference = 'Stop'\n"
            "Import-Module '%s' -Force\ntry {\n%s\n} catch {\n"
            "  [Console]::Out.WriteLine('STOPPED ' + $_.Exception.Message)\n  exit 1\n}\n" % (MODULE, script))
    shell = shutil.which("pwsh") or shutil.which("powershell")
    ran = subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-EncodedCommand",
         base64.b64encode(body.encode("utf-16-le")).decode("ascii")],
        cwd=cwd, capture_output=True, text=True, timeout=180)
    return ran.returncode, ran.stdout + ran.stderr


def _q(s) -> str:
    return "'%s'" % str(s).replace("'", "''")


@pytest.fixture(scope="module")
def signed_file():
    """A file on this machine with a valid, timestamped Authenticode
    signature from a real CA, and its signer's subject, issuer and
    thumbprint. The Python running this suite ships one."""
    if os.name != "nt":
        pytest.skip("Authenticode is read on Windows")
    for p in (Path(sys.base_prefix) / "python.exe", Path(sys.base_prefix) / "python3.dll"):
        if not p.is_file():
            continue
        code, out = _ps("$s = Get-AuthenticodeSignature -LiteralPath %s\n"
                        "if ($s.Status -eq 'Valid' -and $s.TimeStamperCertificate) {\n"
                        "  [Console]::Out.WriteLine((@{s=$s.SignerCertificate.Subject; i=$s.SignerCertificate.Issuer;"
                        " t=$s.SignerCertificate.Thumbprint} | ConvertTo-Json -Compress)) }" % _q(p))
        if code == 0 and out.strip().startswith("{"):
            return p, json.loads(out.strip().splitlines()[-1])
    pytest.skip("no validly signed and timestamped file beside the Python running this suite")


@needs_windows
def test_production_accepts_only_the_exact_subject_and_issuer(signed_file):
    path, cert = signed_file
    ok = "Assert-PaperPullSignature -Path %s -Mode production -ExpectedSubject %s -ExpectedIssuer %s | Out-Null"
    code, out = _ps(ok % (_q(path), _q(cert["s"]), _q(cert["i"])))
    assert code == 0, out
    near = [cert["s"] + " ", cert["s"].swapcase(), cert["s"].replace("CN=", "CN=X"), "CN=SignPath Foundation"]
    for subject in near:
        code, out = _ps(ok % (_q(path), _q(subject), _q(cert["i"])))
        assert code == 1 and "is signed by" in out, (subject, out)
    code, out = _ps(ok % (_q(path), _q(cert["s"]), _q(cert["i"] + ", O=Other")))
    assert code == 1 and "issued by" in out, out
    code, out = _ps("Assert-PaperPullSignature -Path %s -Mode production | Out-Null" % _q(path))
    assert code == 1 and "expected subject and issuer" in out, out


@needs_windows
def test_a_signature_without_a_timestamp_is_refused(signed_file):
    """The real signature, read by Windows, with only its timestamp taken
    away. Every other rule passes, so the timestamp is what stops it."""
    path, cert = signed_file
    base = ("$s = Get-AuthenticodeSignature -LiteralPath %s\n"
            "$sig = [pscustomobject]@{ Status = $s.Status; SignerCertificate = $s.SignerCertificate;"
            " TimeStamperCertificate = %s }\n"
            "Test-PaperPullSignature -Signature $sig -Path %s -Mode production -ExpectedSubject %s"
            " -ExpectedIssuer %s | Out-Null")
    code, out = _ps(base % (_q(path), "$s.TimeStamperCertificate", _q(path), _q(cert["s"]), _q(cert["i"])))
    assert code == 0, out
    code, out = _ps(base % (_q(path), "$null", _q(path), _q(cert["s"]), _q(cert["i"])))
    assert code == 1 and "without a timestamp" in out, out


@needs_windows
def test_the_test_mode_takes_only_the_pinned_self_signed_certificate(signed_file):
    path, cert = signed_file
    check = "Assert-PaperPullSignature -Path %s -Mode test -ExpectedThumbprint %s | Out-Null"
    code, out = _ps(check % (_q(path), _q("0" * 40)))
    assert code == 1 and "not the pinned SignPath test certificate" in out, out
    code, out = _ps(check % (_q(path), _q(cert["t"])))
    assert code == 1 and "not self-signed" in out, out


@needs_windows
def test_an_unsigned_or_changed_file_is_refused(signed_file, tmp_path):
    path, cert = signed_file
    unsigned = tmp_path / "PaperPull.exe"
    unsigned.write_bytes(b"MZ" + b"\0" * 64)
    changed = tmp_path / "changed.exe"
    changed.write_bytes(path.read_bytes() + b"\0")
    for f in (unsigned,):
        code, out = _ps("Assert-PaperPullSignature -Path %s -Mode production -ExpectedSubject %s -ExpectedIssuer %s"
                        % (_q(f), _q(cert["s"]), _q(cert["i"])))
        assert code == 1 and "is not validly signed" in out, out
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert _ps("Assert-SameFile -Path %s -Sha256 %s" % (_q(path), _q(digest.upper())))[0] == 0
    code, out = _ps("Assert-SameFile -Path %s -Sha256 %s" % (_q(changed), _q(digest)))
    assert code == 1 and "is not the file that was signed" in out, out


@needs_windows
def test_scripts_never_trust_a_certificate_in_the_production_mode():
    for script in SIGNPATH.glob("*.ps1"):
        text = script.read_text(encoding="utf-8")
        if script.name == "trust-test-certificate.ps1":
            assert "GITHUB_ACTIONS" in text
            continue
        assert "X509Store" not in text, script.name
        if "trust-test-certificate.ps1" in text:
            assert re.search(r"if \(\$Mode -eq 'test'\) \{ \$trusted = & ", text), script.name
    module = MODULE.read_text(encoding="utf-8")
    assert "X509Store" not in module and "-like" not in module.split("function Assert-PaperPullSignature")[1].split(
        "function Get-Sha256")[0]


def _tree(root: Path, files: dict) -> Path:
    for rel, data in files.items():
        p = root.joinpath(*rel.split("\\"))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    manifest = root.parent / (root.name + ".sha256")
    manifest.write_text("".join("%s  %s\n" % (hashlib.sha256(d).hexdigest(), rel)
                                for rel, d in sorted(files.items())), encoding="ascii")
    return manifest


@needs_windows
def test_the_upstream_python_must_be_the_archive_s_and_nothing_else(tmp_path):
    files = {"python\\python.exe": b"MZ1", "python\\DLLs\\_ssl.pyd": b"MZ2", "python\\vcruntime140.dll": b"MZ3"}
    check = "[Console]::Out.WriteLine((Assert-UpstreamFiles -Root %s -Manifest %s))"
    root = tmp_path / "ok"
    manifest = _tree(root, files)
    (root / "python" / "Lib").mkdir()
    (root / "python" / "Lib" / "package.pyd").write_bytes(b"not the interpreter's")
    code, out = _ps(check % (_q(root), _q(manifest)))
    assert code == 0 and out.strip().endswith("3"), out

    cases = {
        "changed": (lambda r: (r / "python" / "DLLs" / "_ssl.pyd").write_bytes(b"MZ2 signed"), "Changed since"),
        "missing": (lambda r: (r / "python" / "python.exe").unlink(), "Missing from"),
        "added": (lambda r: (r / "python" / "DLLs" / "new.dll").write_bytes(b"MZ"), "Not from the checked archive"),
    }
    for case, (spoil, said) in cases.items():
        root = tmp_path / case
        manifest = _tree(root, files)
        spoil(root)
        code, out = _ps(check % (_q(root), _q(manifest)))
        assert code == 1 and said in out, (case, out)
    empty = tmp_path / "empty.sha256"
    empty.write_text("", encoding="ascii")
    code, out = _ps(check % (_q(tmp_path / "ok"), _q(empty)))
    assert code == 1 and "lists no file" in out, out


def test_a_release_is_never_signed_by_someone_its_own_update_check_refuses():
    tool = SIGNPATH / "updater_accepts.py"
    py = sys.executable
    env = dict(os.environ, PYTHONPATH=str(REPO / "core"))
    ran = subprocess.run([py, str(tool), "CN=SignPath Foundation, O=SignPath Foundation, C=US",
                          "CN=Some CA, O=Some Company, C=US"], capture_output=True, text=True, env=env, timeout=60)
    assert ran.returncode == 1 and "does not accept" in ran.stdout, ran.stdout + ran.stderr
    ran = subprocess.run([py, str(tool), "CN=Bryan Rhee, O=Bryan Rhee, L=Town, S=State, C=US",
                          "CN=Microsoft ID Verified CS EOC CA 04, O=Microsoft Corporation, C=US"],
                         capture_output=True, text=True, env=env, timeout=60)
    assert ran.returncode == 0, ran.stdout + ran.stderr
    names = [n for n, _ in _steps(RELEASE, "build")]
    assert names.index("Check the update check accepts the production signer") < names.index("Sign the launcher")
    verify = (SIGNPATH / "verify-packages.ps1").read_text(encoding="utf-8")
    assert "updater_accepts.py $signer.Subject $signer.Issuer" in verify
