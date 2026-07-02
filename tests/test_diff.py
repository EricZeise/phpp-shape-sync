import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from phpp_shape_sync.diff import diff_shapes


def test_no_prior_cache_reports_everything_added() -> None:
    new = {"A": {"x": 1, "y": 2}}
    lines = diff_shapes(None, new)
    assert lines == ["+ A.x = 1", "+ A.y = 2"]


def test_no_changes_reports_empty() -> None:
    data = {"A": {"x": 1}}
    assert diff_shapes(data, data) == []


def test_added_removed_and_changed_leaves() -> None:
    old = {"A": {"x": 1, "y": 2}}
    new = {"A": {"x": 1, "y": 3, "z": 4}}
    lines = diff_shapes(old, new)
    assert lines == ["+ A.z = 4", "~ A.y: 2 -> 3"]


def test_options_dict_treated_as_single_leaf_not_flattened() -> None:
    old = {"A": {"field": {"options": {"1": "one"}}}}
    new = {"A": {"field": {"options": {"1": "one", "2": "two"}}}}
    lines = diff_shapes(old, new)
    assert lines == ["~ A.field.options: {'1': 'one'} -> {'1': 'one', '2': 'two'}"]
