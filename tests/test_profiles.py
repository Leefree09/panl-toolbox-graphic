"""Public profile metadata for the GUI dropdown."""

from panl_toolbox_graphic import profiles


def test_default_profile_is_recommended():
    assert profiles.DEFAULT_PROFILE == "recommended"


def test_five_public_profiles_in_order():
    assert list(profiles.PROFILES) == [
        "recommended", "fast", "compact", "archival", "original",
    ]


def test_display_names_are_title_cased():
    expected = ["Recommended", "Fast", "Compact", "Archival", "Original"]
    assert profiles.all_display_names() == expected


def test_display_name_round_trip():
    for cli_name, spec in profiles.PROFILES.items():
        assert profiles.display_name(cli_name) == spec.display_name
        assert profiles.from_display_name(spec.display_name) == cli_name


def test_display_name_unknown_falls_back_to_titlecase():
    assert profiles.display_name("reader-balanced-tiled-smart") == \
        "Reader Balanced Tiled Smart"


def test_from_display_name_unknown_lowercases():
    assert profiles.from_display_name("Mystery") == "mystery"


def test_long_help_mentions_locked_recommended_settings():
    """The Recommended profile's tooltip text should describe what
    the locked flagship settings actually are, so a user reading
    the GUI knows they're getting AVIF speed=6 cq=20 etc."""
    text = profiles.PROFILES["recommended"].long_help.lower()
    assert "avif" in text
    assert "speed=6" in text
    assert "cq=20" in text
    assert "audit" in text


def test_each_profile_has_short_and_long_help():
    for spec in profiles.PROFILES.values():
        assert spec.short_help, f"{spec.cli_name} missing short_help"
        assert spec.long_help, f"{spec.cli_name} missing long_help"
        # Short help is for the UI label - keep it concise.
        assert len(spec.short_help) <= 80, \
            f"{spec.cli_name} short_help too long: {spec.short_help!r}"
