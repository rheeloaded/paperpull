import shutil
import subprocess
from pathlib import Path
import pytest
from paperpull_core import intake
from atruvia_mailbox import _API_JS

@pytest.mark.parametrize("scenario",[
 "success","messages","thread_attachment","thread_union","thread_conflict","holder_overlap","duplicate","missing_title","cursor_missing","count_changed",
 "missing_permission","rate","unauthorized","cross_origin","prompt","wrong_route","bad_pdf",
 "dom_exact","dom_mismatch","dom_leading_zero","dom_unknown","dom_duplicate","dom_hidden",
 "dom_nested_marker","dom_bad_structure","dom_missing",
])
def test_api_bridge(tmp_path,scenario):
    node=shutil.which("node")
    if not node:
        pytest.skip("Node is only needed for development tests")
    js=tmp_path/"bridge.js"
    js.write_text(intake.reading(_API_JS),encoding="utf-8")
    subprocess.run([node,str(Path(__file__).with_name("harness.cjs")),str(js),scenario],check=True,timeout=15)
