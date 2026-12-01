import json

from voicerelay.config import Settings, load_settings, save_settings


def test_first_run_creates_defaults(tmp_path):
    path = tmp_path / "config.json"
    settings = load_settings(path)
    assert path.exists()
    assert settings.find_platform("Claude").input_name == "Prompt"


def test_round_trip(tmp_path):
    path = tmp_path / "config.json"
    settings = Settings(step_delay_ms=75)
    settings.platforms[0].hotkey = "<ctrl>+<alt>+s"
    save_settings(settings, path)
    assert load_settings(path) == settings


def test_unknown_keys_are_ignored(tmp_path):
    path = tmp_path / "config.json"
    data = Settings().to_dict()
    data["removed_option"] = True
    data["platforms"][0]["old_field"] = "x"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert load_settings(path) == Settings()


def test_broken_file_falls_back_to_defaults_and_is_kept(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{not json", encoding="utf-8")
    assert load_settings(path) == Settings()
    assert path.read_text(encoding="utf-8") == "{not json"
