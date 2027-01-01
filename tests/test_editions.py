from app.parsing.editions import version_label


def test_versions_are_named():
    assert version_label(["Spider-Man.Brand.New.Day.2026.EXTENDED.1080p"]) == "Extended Cut"
    assert version_label(["Avengers Endgame 2019 Encore 2160p"]) == "Encore"
    assert version_label(["The Office US S01E01 Superfan Episodes"]) == "Superfan Episode"
    assert version_label(["Blade Runner 1982 The Final Cut"]) == "Final Cut"
    assert version_label(["Spider-Man Brand New Day 2026 1080p"]) == ""
    assert version_label(["Uncut.Gems.2019.1080p"], ["Uncut Gems"]) == ""
