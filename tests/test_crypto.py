from app.config_model import UserConfig, load_config
from app.crypto import decrypt_config, encrypt_config


def test_config_codec_roundtrip():
    cfg = UserConfig(
        debridServices=[{"service": "torbox", "apiKey": "k"}],
        totalResults=10, resultsPerProvider=2, maxReturnPerQuality=4,
    )
    token = encrypt_config(cfg.model_dump_json())
    loaded = load_config(token)
    assert loaded.debridServices[0].service == "torbox"
    assert loaded.totalResults == 10


def test_invalid_token():
    assert decrypt_config("not-a-real-token") is None
    assert load_config("not-a-real-token") is None
