from src.patentmind.ontology import extract_concepts


def test_extracts_explainable_concepts():
    matches = extract_concepts("采用蛇形流道液冷板降低电芯温差")
    keys = {item.key for item in matches}
    assert {"cooling_plate", "flow_channel"}.issubset(keys)
    assert all(item.evidence for item in matches)

