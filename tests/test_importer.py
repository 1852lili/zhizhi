import pandas as pd

from src.patentmind.importer import normalize_name, validate_dataframe


def test_validates_required_columns():
    frame = pd.DataFrame([{"publication_number": "X", "title": "T"}])
    assert "abstract" in validate_dataframe(frame)[0]


def test_normalizes_organization_names():
    assert normalize_name("示例汽车（中国）有限公司") == "示例汽车中国有限公司"

