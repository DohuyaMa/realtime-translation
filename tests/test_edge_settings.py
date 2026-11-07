from src.core.runtime import resolve_edge_settings


def test_auto_mode_derivation():
    assert resolve_edge_settings({}, {}).effective_mode() == "transcribe"
    local = {"services": {"local": {"llm": "http://l", "tts": "http://t"}}}
    assert resolve_edge_settings(local, {}).effective_mode() == "translate"
    django = {"services": {"django_urls": ["http://d"], "django_token_file": "/t"}}
    assert resolve_edge_settings(django, {}).effective_mode() == "translate"
    only_llm = {"services": {"local": {"llm": "http://l"}}}
    assert resolve_edge_settings(only_llm, {}).effective_mode() == "transcribe"


def test_env_overrides_config_and_marks_managed():
    cfg = {"services": {"local": {"asr": "http://cfg:9"}}}
    env = {
        "RT_EDGE_LOCAL_ASR_URL": "http://a:1/",
        "RT_EDGE_DJANGO_URLS": "http://d1,http://d2/",
        "RT_EDGE_ALLOWED_SERVICES": "llm:node-a, tts:node-b",
        "RT_EDGE_LOCAL_TOKEN_FILE": "/run/x",
    }
    s = resolve_edge_settings(cfg, env)
    assert s.local.asr == "http://a:1"
    assert s.django_urls == ("http://d1", "http://d2")
    assert s.allowed_services == ("llm:node-a", "tts:node-b")
    assert s.local_token_file == "/run/x"
    assert {"local.asr", "django_urls", "allowed_services"} <= s.managed


def test_defaults():
    s = resolve_edge_settings({}, {})
    assert s.local.asr == "http://127.0.0.1:8091"
    assert s.local.llm is None and s.local.tts is None
    assert s.local_token_file == "/run/llama/local-token"
    assert s.allowed_services is None
    assert s.validate() == []


def test_django_requires_token_file_and_allowed_format():
    s = resolve_edge_settings({"services": {"django_urls": ["http://d"]}}, {})
    assert any("django_token_file" in e for e in s.validate())
    s = resolve_edge_settings({"services": {"allowed_services": ["llm-node-a"]}}, {})
    assert any("allowed_services" in e for e in s.validate())


def test_obsolete_keys_are_reported(caplog):
    from loguru import logger

    seen = []
    sink = logger.add(lambda m: seen.append(str(m)), level="WARNING")
    try:
        resolve_edge_settings(
            {"services": {"asr_urls": ["http://x"], "llm": {"django_urls": []}}}, {}
        )
    finally:
        logger.remove(sink)
    assert any("asr_urls" in m and "llm.django_urls" in m for m in seen)


def test_keys_of_the_removed_pause_segmenter_are_ignored_visibly():
    from loguru import logger

    seen = []
    sink = logger.add(lambda m: seen.append(str(m)), level="WARNING")
    try:
        s = resolve_edge_settings(
            {
                "segmentation": {"transcribe": {"chunk_max_s": 1200}},
                "services": {"asr": {"previous_words": 30}},
            },
            {},
        )
    finally:
        logger.remove(sink)
    assert s.validate() == []
    assert any(
        "removed pause segmenter" in m and "services.asr.previous_words" in m
        for m in seen
    )


def test_translate_mode_requires_llm_and_tts():
    errors = resolve_edge_settings({"services": {"mode": "translate"}}, {}).validate()
    assert len(errors) == 2


def test_record_session_flag_from_config_and_env():
    import pytest

    from src.core.runtime import resolve_edge_settings

    assert resolve_edge_settings({}, {}).record_session is False
    on = resolve_edge_settings({"services": {"record_session": True}}, {})
    assert on.record_session is True and "record_session" not in on.managed
    env = resolve_edge_settings({}, {"RT_EDGE_RECORD_SESSION": "1"})
    assert env.record_session is True and "record_session" in env.managed
    with pytest.raises(ValueError):
        resolve_edge_settings({"services": {"record_session": "maybe"}}, {})


def test_llm_model_setting_is_ignored_visibly():
    """The llama worker ignores a chat request's model: the edge has no
    model setting any more; an old key / env is reported, not used."""
    from loguru import logger

    seen = []
    sink = logger.add(lambda m: seen.append(str(m)), level="WARNING")
    try:
        s = resolve_edge_settings(
            {"services": {"llm": {"model": "m"}}}, {"RT_EDGE_LLM_MODEL": "m"}
        )
    finally:
        logger.remove(sink)
    assert not hasattr(s.llm, "model")
    assert "llm.model" not in s.managed
    assert any("services.llm.model / RT_EDGE_LLM_MODEL ignored" in m for m in seen)
