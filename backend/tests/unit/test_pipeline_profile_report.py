import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "profile_report", Path(__file__).resolve().parents[2] / "scripts/pipeline_profile_report.py"
)
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


def test_summary_filters_payloads():
    result = report.summarize([
        '{"pipeline_stage":"render_clip","pipeline_elapsed_ms":10,"pipeline_outcome":"returned","user_id":"synthetic"}',
        '{"pipeline_stage":"render_clip","pipeline_elapsed_ms":30,"pipeline_outcome":"exception"}',
        '{"pipeline_stage":"render_clip","pipeline_elapsed_ms":NaN,"pipeline_outcome":"returned"}',
        '{"pipeline_stage":"unknown","pipeline_elapsed_ms":2,"pipeline_outcome":"returned"}',
        '[]', 'invalid',
    ])
    assert result == {"render_clip": {"count": 2, "median_ms": 20,
                                      "p95_ms": 30, "outcomes": {"returned": 1, "exception": 1}}}
