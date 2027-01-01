from app.pipeline import _ds_name


def test_every_direct_label_ends_in_ds_once():
    assert _ds_name("InfiniTerra\n1080p") == "InfiniTerra\n1080p DS"
    assert _ds_name("InfiniTerra\n[HDH] DS") == "InfiniTerra\n[HDH] DS"
    assert _ds_name("InfiniTerra\nDS") == "InfiniTerra\nDS"
