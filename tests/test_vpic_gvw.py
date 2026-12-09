from app.vpic import _extract_fields
from scripts.clear_generic_gvw import is_generic_gvw


def test_vin_decode_never_suggests_generic_gvw_class():
    result = {
        "ErrorCode": "0", "Make": "FREIGHTLINER", "ModelYear": "2023",
        "GVWR": "Class 8: 33,001 lb and above (14,969 kg and above)",
    }
    suggestions = _extract_fields(result)["suggestions"]
    assert "factory_gvw" not in suggestions
    assert suggestions["make"] == "FREIGHTLINER"


def test_generic_gvw_pattern_matches_only_vpic_class_strings():
    for generic in (
        "Class 8: 33,001 lb and above (14,969 kg and above)",
        "Class 2E: 6,001 - 7,000 lb (2,722 - 3,175 kg)",
        "Class 1A: 3,000 lb or less (1,360 kg or less)",
        "  Class 5: 16,001 - 19,500 lb (7,258 - 8,845 kg) ",
    ):
        assert is_generic_gvw(generic), generic
    for real in ("66000", "29,937 kg", "56000 lb", "Class 8", "Class 8 - 66,000 lb per decal", "", None):
        assert not is_generic_gvw(real), real
