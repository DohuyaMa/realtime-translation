import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from src.core.runtime import EdgeSettings, resolve_edge_settings  # noqa: E402
from src.ui.widgets.service_status_panel import (  # noqa: E402
    SERVICES,
    ServiceStatusPanel,
)
from src.ui.widgets.settings_dialog import SettingsDialog  # noqa: E402

_WINDOWS = []


def _window(ctl):
    from src.ui.widgets.main_window import MainWindow

    win = MainWindow(ctl)
    _WINDOWS.append(win)
    return win


@pytest.fixture(scope="module")
def app():
    qapp = QApplication.instance() or QApplication([])
    yield qapp
    # Close the windows (stops their status-polling threads) and collect the
    # widgets while Qt is alive: collecting PySide wrappers at interpreter
    # shutdown can segfault.
    import gc

    while _WINDOWS:
        win = _WINDOWS.pop()
        win.minimize_to_tray.setChecked(False)
        win.close()
    qapp.processEvents()
    gc.collect()


def test_services_labels():
    assert SERVICES == {
        "asr": "ASR (rt-asr)",
        "phonetic": "Фонетика (rt-phonetic)",
        "llm": "Переклад (LLM)",
        "tts": "TTS (rt-tts)",
    }


def test_status_panel_shows_serving_nodes(app):
    panel = ServiceStatusPanel()
    panel.update_status(
        {
            "discovery": "cache",
            "active": {
                "asr": {
                    "url": "http://127.0.0.1:8091",
                    "node": "node-b",
                    "local": True,
                },
                "tts": None,
            },
            "session": {
                "active": "http://node-a:8080",
                "node": "node-a",
                "session_id": "s1",
                "local": False,
                "down": ["http://127.0.0.1:8080"],
            },
            "health": {
                "asr": [{"ready": True}],
                "tts": [],
                "llm": [{"ready": True, "model": "m"}],
            },
        }
    )
    detail = panel._details["llm"].text()
    assert "node-a" in detail and "s1" in detail and "127.0.0.1:8080" in detail
    assert panel._texts["llm"].text() == "сесія"
    assert panel._texts["asr"].text() == "1/1 готові"
    asr = panel._details["asr"].text()
    assert "node-b" in asr and "локальний" in asr and "кеш" in asr


@pytest.mark.parametrize(
    "phonetic, text, shown",
    [
        (
            {"mode": "off", "error": "вимкнено в налаштуваннях"},
            "вимкнено",
            "лише з whisper",
        ),
        (
            {"mode": "unavailable", "error": "phonetic: unreachable"},
            "не налаштовано",
            "phonetic: unreachable",
        ),
        (
            {"mode": "no_language", "error": "фонетика недоступна для польської мови"},
            "не налаштовано",
            "фонетика недоступна для польської мови: переклад лише з whisper",
        ),
        ({"mode": "on", "error": None}, "1/1 готові", "увімкнена"),
    ],
)
def test_status_panel_shows_phonetic_mode(app, phonetic, text, shown):
    panel = ServiceStatusPanel()
    entries = [{"ready": True}] if phonetic["mode"] == "on" else []
    panel.update_status(
        {
            "phonetic": phonetic,
            "use": {"phonetic": "off" if phonetic["mode"] == "off" else None},
            "choices": {"phonetic": []},
            "health": {"phonetic": entries},
            "gate_dropped": 2,
        }
    )
    assert panel._texts["phonetic"].text() == text
    assert shown in panel._details["phonetic"].text()
    assert "галюцинацію whisper" in panel._timing.text()
    box = panel._use["phonetic"]
    assert box.findData("off") >= 0
    assert box.currentData() == ("off" if phonetic["mode"] == "off" else None)


def test_settings_dialog_phonetic_use_and_sound_prompts_saved(app, cfg):
    from src.core.prompt import DEFAULT_SOUND_USER_TEMPLATE
    from src.ui.widgets.settings_dialog import current_settings

    dlg = SettingsDialog(current_settings(), services=[])
    assert dlg.phonetic_tab.service.kind == "phonetic"
    box = dlg.endpoints_tab.use["phonetic"]
    box.setCurrentIndex(box.findData("off"))
    tpl = "HEARD: {{sound_text}}\nWHISPER: {{text}}"
    dlg.llm_tab.sound_user_template.setPlainText(tpl)
    assert "HEARD: нова модель" in dlg.llm_tab.preview.toPlainText()
    dlg.accept()
    saved = _saved(cfg)["services"]
    assert saved["use"]["phonetic"] == "off"
    assert saved["llm"]["sound_user_template"] == tpl
    assert "sound_system_prompt" not in saved["llm"]  # default: not frozen
    dlg = SettingsDialog(current_settings(), services=[])
    dlg.llm_tab.sound_user_template.setPlainText("{{text}}")  # no {{sound_text}}
    dlg.accept()
    assert "sound_text" in dlg.error_label.text()
    assert DEFAULT_SOUND_USER_TEMPLATE != tpl


def test_endpoints_dialog_values(app):
    s = resolve_edge_settings({"services": {"local": {"tts": "http://t:2"}}}, {})
    dlg = SettingsDialog(s, services=[])
    dlg.endpoints_tab.django_urls.setPlainText("http://a:1\nhttp://b:2")
    dlg.endpoints_tab.local["asr"].setText("http://x:1")
    v = dlg.values()
    assert v["services.django_urls"] == ["http://a:1", "http://b:2"]
    assert v["services.local.asr"] == "http://x:1"
    assert v["services.local.tts"] == "http://t:2"
    assert v["services.allowed_services"] is None
    assert not any(k.startswith("segmentation.") for k in v)  # S5: no segmenter
    assert v["services.mode"] == "auto"


def test_managed_fields_disabled(app):
    s = resolve_edge_settings({}, {"RT_EDGE_LOCAL_ASR_URL": "http://e:1"})
    dlg = SettingsDialog(s, services=[])
    assert not dlg.endpoints_tab.local["asr"].isEnabled()
    assert isinstance(s, EdgeSettings)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    from src.core import config as cfgmod
    from src.core import runtime

    for k in list(os.environ):
        if k.startswith("RT_EDGE_"):
            monkeypatch.delenv(k)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    mgr = cfgmod.ConfigManager(str(tmp_path))
    monkeypatch.setattr(cfgmod, "_config_manager", mgr)
    runtime.reset_runtime_config()
    yield mgr
    runtime.reset_runtime_config()


def _saved(mgr):
    import yaml

    return yaml.safe_load(open(mgr.config_file)) if mgr.config_file.exists() else {}


def test_accept_persists_and_emits(app, cfg):
    from src.ui.widgets.settings_dialog import current_settings

    dlg = SettingsDialog(current_settings(), services=[])
    got = []
    dlg.settings_changed.connect(got.append)
    dlg.endpoints_tab.local["asr"].setText("http://a:1")
    dlg.accept()
    assert got and got[0].local.asr == "http://a:1"
    assert _saved(cfg)["services"]["local"]["asr"] == "http://a:1"


def test_invalid_keeps_dialog_open_and_unsaved(app, cfg):
    from src.ui.widgets.settings_dialog import current_settings

    dlg = SettingsDialog(current_settings(), services=[])
    dlg.endpoints_tab.mode.setCurrentText("translate")
    dlg.accept()
    assert "translate mode" in dlg.error_label.text()
    assert dlg.result() == 0
    assert "mode" not in (_saved(cfg).get("services") or {})


def test_managed_not_saved(app, cfg, monkeypatch):
    from src.ui.widgets.settings_dialog import current_settings

    monkeypatch.setenv("RT_EDGE_LOCAL_ASR_URL", "http://env:1")
    dlg = SettingsDialog(current_settings(), services=[])
    dlg.llm_tab.context_pairs.setValue(7)
    dlg.accept()
    saved = _saved(cfg)["services"]
    assert "asr" not in (saved.get("local") or {})
    assert saved["llm"]["context_pairs"] == 7


def test_main_window_constructs(app, cfg):
    import time
    from unittest.mock import MagicMock

    ctl = MagicMock()
    ctl.get_input_devices.return_value = []
    ctl.get_output_devices.return_value = []
    ctl.get_status.return_value = {"running": True}
    win = _window(ctl)
    assert win.service_status_panel.get_service_names() == [
        "asr",
        "phonetic",
        "llm",
        "tts",
    ]
    win._apply_ui_update({"input": 0.5, "health": {}})
    win.on_general_settings_changed(resolve_edge_settings({}, {}))
    for _ in range(100):
        app.processEvents()
        if not win._busy:
            break
        time.sleep(0.02)
    win.toggle_translation()
    assert not win.translate_button.isEnabled()
    for _ in range(100):
        app.processEvents()
        if win.translate_button.isEnabled():
            break
        time.sleep(0.02)
    assert win.translate_button.text() == "Stop Translation"
    ctl.reconfigure_services.assert_called_once()


def _wait(app, cond):
    import time

    for _ in range(200):
        app.processEvents()
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("condition not reached")


def test_kill_switch_stops_and_starts(app, cfg):
    from unittest.mock import MagicMock

    from src.ui.widgets.main_window import POWER_OFF_TEXT, POWER_ON_TEXT

    ctl = MagicMock()
    ctl.get_input_devices.return_value = []
    ctl.get_output_devices.return_value = []
    ctl.get_status.return_value = {"running": False}
    ctl.standby.return_value = []
    ctl.resume.return_value = []
    win = _window(ctl)
    assert win.power_button.text() == POWER_OFF_TEXT
    win.toggle_power()
    assert not win.power_button.isEnabled()
    _wait(app, lambda: win.power_button.isEnabled())
    ctl.standby.assert_called_once()
    assert win.power_button.text() == POWER_ON_TEXT
    assert win.tray_power_action.text() == POWER_ON_TEXT
    assert not win.translate_button.isEnabled()
    assert "зупинено" in win.tray_icon.toolTip()
    assert "зупинено" in win.power_label.text()
    win.tray_power_action.trigger()
    _wait(app, lambda: win.power_button.isEnabled())
    ctl.resume.assert_called_once()
    assert win.power_button.text() == POWER_OFF_TEXT
    assert win.translate_button.isEnabled()


def test_kill_switch_errors_are_shown(app, cfg):
    from unittest.mock import MagicMock

    ctl = MagicMock()
    ctl.get_input_devices.return_value = []
    ctl.get_output_devices.return_value = []
    ctl.get_status.return_value = {"running": False}
    ctl.standby.return_value = ["tts: model unload: unreachable"]
    win = _window(ctl)
    win.toggle_power()
    _wait(app, lambda: win.power_button.isEnabled())
    assert win.app_state().badge == "error"
    assert "tts: model unload: unreachable" in win.tray_icon.toolTip()


def test_device_choices_are_applied_and_saved(app, cfg):
    from unittest.mock import MagicMock

    from src.ui.widgets.main_window import DEFAULT_INPUT_TEXT, DEFAULT_OUTPUT_TEXT

    sinks = [
        {"name": "rt_virtual_output", "description": "RT Переклад → мікрофон"},
        {"name": "phones", "description": "Jabra"},
    ]
    ctl = MagicMock()
    ctl.get_input_devices.return_value = [{"name": "mic2", "description": "Mic 2"}]
    ctl.get_output_devices.return_value = sinks
    ctl.set_input_device.return_value = True
    ctl.set_output_device.return_value = True
    ctl.set_monitor_device.return_value = True
    win = _window(ctl)
    assert win.input_device_combo.itemText(0) == DEFAULT_INPUT_TEXT
    assert win.output_device_combo.itemText(0) == DEFAULT_OUTPUT_TEXT
    # nothing saved yet: defaults are applied, the monitor is off
    ctl.set_input_device.assert_called_with(None)
    ctl.set_output_device.assert_called_with(None)
    ctl.set_monitor_device.assert_called_with(None)
    assert not win.monitor_check.isChecked()
    assert not _saved(cfg).get("audio")
    win.input_device_combo.setCurrentIndex(1)
    win.output_device_combo.setCurrentIndex(1)
    win.monitor_device_combo.setCurrentIndex(1)
    win.monitor_check.setChecked(True)
    ctl.set_input_device.assert_called_with("mic2")
    ctl.set_output_device.assert_called_with("rt_virtual_output")
    ctl.set_monitor_device.assert_called_with("phones")
    assert _saved(cfg)["audio"] == {
        "input_device": "mic2",
        "output_device": "rt_virtual_output",
        "monitor_enabled": True,
        "monitor_device": "phones",
    }
    # a new window restores and applies the saved choices
    ctl.reset_mock()
    win2 = _window(ctl)
    assert win2.output_device_combo.currentData() == "rt_virtual_output"
    assert win2.monitor_check.isChecked()
    ctl.set_input_device.assert_called_with("mic2")
    ctl.set_monitor_device.assert_called_with("phones")
    # back to the defaults: nothing left in config.yml
    win2.monitor_check.setChecked(False)
    win2.input_device_combo.setCurrentIndex(0)
    win2.output_device_combo.setCurrentIndex(0)
    ctl.set_monitor_device.assert_called_with(None)
    assert (_saved(cfg).get("audio") or {}) == {"monitor_device": "phones"}


def test_input_device_failure_is_shown_and_not_saved(app, cfg):
    from unittest.mock import MagicMock

    ctl = MagicMock()
    ctl.get_input_devices.return_value = [{"name": "bad", "description": "Bad"}]
    ctl.get_output_devices.return_value = []
    ctl.set_input_device.side_effect = lambda n: n != "bad"
    ctl.last_error.return_value = "parec from bad failed"
    win = _window(ctl)
    errors = []
    win.status_manager.log_error = errors.append
    win.input_device_combo.setCurrentIndex(1)
    assert any("parec from bad failed" in e for e in errors)
    assert not (_saved(cfg).get("audio") or {}).get("input_device")


def test_status_callback_from_worker_runs_on_gui_thread(app, cfg):
    import threading
    import time
    from unittest.mock import MagicMock

    ctl = MagicMock()
    ctl.get_input_devices.return_value = []
    ctl.get_output_devices.return_value = []
    ctl.get_status.return_value = {"running": True}
    win = _window(ctl)
    seen = []
    win.status_manager.set_status = lambda m: seen.append(
        (m, threading.current_thread() is threading.main_thread())
    )
    win.status_manager.log_info = lambda m: None

    def toggle():
        win.handle_status_update("from worker")
        return True

    ctl.toggle_pipeline = toggle
    win.ui_controller = MagicMock()
    win.ui_controller.toggle_pipeline = toggle
    win.ui_controller.get_status.return_value = {"running": True}
    win.toggle_translation()
    for _ in range(100):
        app.processEvents()
        if win.translate_button.isEnabled():
            break
        time.sleep(0.02)
    assert ("from worker", True) in seen


def test_overlapping_exclusive_tasks_dropped(app, cfg):
    from unittest.mock import MagicMock

    ctl = MagicMock()
    ctl.get_input_devices.return_value = []
    ctl.get_output_devices.return_value = []
    win = _window(ctl)
    win._busy = True
    assert win._run_async(lambda: None, lambda r: None) is False


def test_status_panel_marks_offline_local_worker(app):
    panel = ServiceStatusPanel()
    panel.update_status(
        {
            "discovery": "none",
            "session": {
                "active": "http://127.0.0.1:8080",
                "node": "node-b",
                "local": True,
                "offline": True,
            },
            "health": {},
        }
    )
    assert "офлайн-токен" in panel._details["llm"].text()


def test_allowed_services_selection(app):
    from src.clients import ServiceEntry

    s = resolve_edge_settings({"services": {"allowed_services": ["llm:node-a"]}}, {})
    from src.ui.widgets.settings_dialog import EndpointsTab

    tab = EndpointsTab(
        s,
        services=[
            ServiceEntry("llm", "node-a", "http://c:8080", "t"),
            ServiceEntry("tts", "node-a", "http://c:8093", "t"),
        ],
    )
    assert not tab.allow_all.isChecked()
    assert tab.allowed_values() == ["llm:node-a"]
    assert tab.allowed.isEnabled()  # always selectable
    keys = [
        tab.allowed.item(i).data(Qt.ItemDataRole.UserRole)
        for i in range(tab.allowed.count())
    ]
    tab.allowed.item(keys.index("tts:node-a")).setCheckState(Qt.CheckState.Checked)
    assert sorted(tab.allowed_values()) == ["llm:node-a", "tts:node-a"]
    tab.allow_all.setChecked(True)
    assert tab.values()["services.allowed_services"] is None
    tab.allowed.item(0).setCheckState(
        Qt.CheckState.Unchecked
    )  # unchecking leaves "all"
    assert not tab.allow_all.isChecked()


class FakeServiceClient:
    """rt-asr / rt-tts admin API stand-in for the settings tabs."""

    def __init__(self):
        from src.services.asr.settings import AsrSettings

        self.config = {
            "schema": AsrSettings.field_schema(),
            "values": {
                "model": "whisper-small",
                "beam_size": 1,
                "vad_filter": True,
                "languages": ["pl", "uk"],
                "language": None,
            },
            "source": {"beam_size": "override"},
            "version": 3,
        }
        self.posted = []
        self.actions = []
        self.model_state = {"id": "whisper-small", "state": "ready", "error": None}

    def get_config(self):
        return self.config

    def get_status(self):
        return {
            "ready": self.model_state["state"] == "ready",
            "model": dict(self.model_state, device="cpu"),
            "memory": {"rss_mb": 2800, "swap_mb": 5700, "vram_mb": None},
        }

    def load_model(self, *, timeout_s=None):
        self.actions.append("load")
        self.model_state = dict(
            self.model_state,
            state="downloading",
            download={"done_mb": 1, "total_mb": 4},
        )
        return {"state": "downloading"}

    def unload_model(self, *, timeout_s=None):
        self.actions.append("unload")
        self.model_state = dict(self.model_state, state="unloaded")
        return {"state": "unloaded"}

    def models(self):
        return {
            "models": [
                {"id": "whisper-small", "cached": True, "size": 5 * 10**8},
                {"id": "whisper-large-v3-turbo", "cached": False, "size": 16 * 10**8},
            ],
            "current": "whisper-small",
        }

    def update_config(self, values, version, reset=(), *, timeout_s=None):
        self.posted.append((values, version, timeout_s))
        self.config = {
            **self.config,
            "values": {**self.config["values"], **values},
            "version": version,
        }
        return {**self.config, "reloaded": "model" in values}

    def voices(self):
        return {
            "voices": [
                {"id": "af_heart", "language": "en-us", "gender": "f"},
                {"id": "am_adam", "language": "en-us", "gender": "m"},
            ],
            "default": "af_heart",
        }

    def close(self):
        pass


def _ep(node, url, local=False, kind="asr"):
    from src.clients import Credential, Endpoint

    return Endpoint(kind, node, url, Credential(""), local=local)


def test_asr_panel_lists_cached_models_and_applies_changes(app):
    from src.ui.widgets.service_tabs import AsrTab, Background

    client = FakeServiceClient()
    s = resolve_edge_settings(
        {"services": {"asr": {"prompt": "Kubernetes, NixOS"}}}, {}
    )
    tab = AsrTab(
        s,
        [_ep("node-a", "http://127.0.0.1:8091", True)],
        lambda e: client,
        Background(sync=True),
    )
    assert tab.values() == {"services.asr.prompt": "Kubernetes, NixOS"}
    panel = tab.service
    panel.load()
    model = panel.editors["model"].widget
    labels = [model.itemText(i) for i in range(model.count())]
    assert labels[0] == "whisper-small (кеш)"
    assert labels[1].startswith("whisper-large-v3-turbo (завантажити ~1.6 GB")
    assert panel.changes() == {}
    model.setCurrentIndex(1)
    panel.editors["beam_size"].widget.setValue(5)
    langs = panel.editors["languages"].widget
    en = [langs.item(i).text() for i in range(langs.count())].index("en")
    langs.item(en).setCheckState(Qt.CheckState.Checked)
    assert panel.changes() == {
        "model": "whisper-large-v3-turbo",
        "beam_size": 5,
        "languages": ["en", "pl", "uk"],
    }
    panel.apply()
    values, version, timeout = client.posted[0]
    assert (
        version == 4 and timeout >= 600 and values["model"] == "whisper-large-v3-turbo"
    )
    assert "застосовано (модель перезавантажено)" in panel.status.text()
    assert panel.changes() == {}  # reloaded from the service


def test_tts_voice_picker_from_service(app):
    from src.ui.widgets.service_tabs import Background, TtsTab

    client = FakeServiceClient()
    s = resolve_edge_settings({"services": {"tts": {"voice": "bf_emma"}}}, {})
    tab = TtsTab(
        s,
        [_ep("node-a", "http://127.0.0.1:8093", True, "tts")],
        lambda e: client,
        Background(sync=True),
    )
    assert tab.values() == {"services.tts.voice": "bf_emma", "services.tts.speed": None}
    tab.load_voices()
    ids = [tab.voice.itemData(i) for i in range(tab.voice.count())]
    assert ids == [None, "af_heart", "am_adam", "bf_emma"]  # unknown kept, marked
    tab.voice.setCurrentIndex(2)
    tab.speed_default.setChecked(False)
    tab.speed.setValue(1.25)
    assert tab.values() == {"services.tts.voice": "am_adam", "services.tts.speed": 1.25}


def test_llm_tab_prompt_template_and_reset(app):
    from src.core.runtime import DEFAULT_SYSTEM_PROMPT
    from src.ui.widgets.service_tabs import LlmTab

    s = resolve_edge_settings(
        {
            "services": {
                "llm": {
                    "system_prompt": "Translate {{source_lang}}.",
                    "user_template": "T: {{text}}",
                }
            }
        },
        {},
    )
    tab = LlmTab(s)
    v = tab.values()
    assert v["services.llm.system_prompt"] == "Translate {{source_lang}}."
    assert v["services.llm.user_template"] == "T: {{text}}"
    tab.reset_prompts()
    assert tab.values()["services.llm.system_prompt"] == DEFAULT_SYSTEM_PROMPT
    assert tab.values()["services.llm.user_template"] == "TEXT: {{text}}"


def test_dialog_saves_per_service_settings(app, cfg):
    from src.ui.widgets.settings_dialog import current_settings

    dlg = SettingsDialog(current_settings(), services=[])
    dlg.asr_tab.prompt.setPlainText("NixOS, Kubernetes")
    dlg.llm_tab.user_template.setPlainText("Переклади: {{text}}")
    got = []
    dlg.settings_changed.connect(got.append)
    dlg.accept()
    assert got[0].asr.prompt == "NixOS, Kubernetes"
    assert got[0].llm.user_template == "Переклади: {{text}}"
    saved = _saved(cfg)["services"]
    assert saved["asr"]["prompt"] == "NixOS, Kubernetes"


def test_dialog_rejects_template_without_text(app, cfg):
    from src.ui.widgets.settings_dialog import current_settings

    dlg = SettingsDialog(current_settings(), services=[])
    dlg.llm_tab.user_template.setPlainText("no placeholder")
    dlg.accept()
    assert "must contain {{text}}" in dlg.error_label.text() and dlg.result() == 0


def test_use_choice_lists_local_via_loopback(app):
    from src.clients import ServiceEntry
    from src.ui.widgets.settings_dialog import EndpointsTab

    s = resolve_edge_settings(
        {
            "services": {
                "local": {"node": "node-b", "asr": None},
                "use": {"tts": "node-a"},
            }
        },
        {},
    )
    services = [
        ServiceEntry("asr", "node-b", "http://198.51.100.2:8091", "t"),
        ServiceEntry("asr", "node-a", "http://198.51.100.1:8091", "t"),
        ServiceEntry("tts", "node-a", "http://198.51.100.1:8093", "t"),
    ]
    tab = EndpointsTab(s, services=services)
    asr = tab.use["asr"]
    assert [asr.itemData(i) for i in range(asr.count())] == [None, "node-b", "node-a"]
    assert "127.0.0.1:8091" in asr.itemText(1) and "локальний" in asr.itemText(1)
    assert tab.use["tts"].currentData() == "node-a"
    asr.setCurrentIndex(2)
    v = tab.values()
    assert v["services.use.asr"] == "node-a" and v["services.use.tts"] == "node-a"
    assert "services.use.llm" not in v  # chosen in the Переклад tab


def test_status_panel_use_combo_emits_choice(app):
    panel = ServiceStatusPanel()
    got = []
    panel.use_changed.connect(lambda k, n: got.append((k, n)))
    status = {
        "use": {"asr": None, "tts": "node-a", "llm": None},
        "choices": {
            "asr": [{"node": "node-b", "url": "http://127.0.0.1:8091", "local": True}],
            "tts": [
                {"node": "node-a", "url": "http://198.51.100.1:8093", "local": False}
            ],
            "llm": [],
        },
        "health": {},
    }
    panel.update_status(status)
    assert panel._use["tts"].currentData() == "node-a"
    box = panel._use["asr"]
    assert box.itemText(1) == "node-b (http://127.0.0.1:8091), локальний"
    box.setCurrentIndex(1)
    box.activated.emit(1)
    assert got == [("asr", "node-b")]
    panel.update_status(status)  # same choices: selection not reset
    assert box.currentIndex() == 1


def test_apply_use_persists_and_validates(app, cfg):
    from src.ui.widgets.settings_dialog import apply_use, save_values

    settings, errors = apply_use("asr", "node-a")
    assert not errors and settings.use.asr == "node-a"
    assert _saved(cfg)["services"]["use"]["asr"] == "node-a"
    save_values({"services.allowed_services": ["asr:node-b"]})
    settings, errors = apply_use("asr", "node-a")
    assert settings is None and "not an allowed service" in errors[0]


def test_llm_tab_preview_and_words_per_request(app):
    from src.ui.widgets.service_tabs import LlmTab

    s = resolve_edge_settings(
        {
            "services": {
                "llm": {"user_template": "[{{source_lang}}->{{target_lang}}] {{text}}"}
            }
        },
        {},
    )
    tab = LlmTab(s)
    assert tab.words_per_request.value() == 40
    text = tab.preview.toPlainText()
    assert (
        "[system] You are a professional simultaneous interpreter" in text
        and "Polish" in text
    )
    assert (
        "[запит 1/1, {{text}} = 16 слів] [Polish->English] Dzień dobry wszystkim."
        in text
    )
    tab.words_per_request.setValue(3)
    lines = tab.preview.toPlainText().splitlines()
    assert lines[2] == (
        "[запит 1/6, {{text}} = 3 слів] [Polish->English] Dzień dobry wszystkim."
    )
    assert tab.values()["services.llm.words_per_request"] == 3
    tab.user_template.setPlainText("no placeholder")
    assert "must contain {{text}}" in tab.preview.toPlainText()


def test_llm_tab_shows_legacy_template_notice(app):
    from src.ui.widgets.service_tabs import LlmTab

    s = resolve_edge_settings({"services": {"llm": {"user_template": "T: {text}"}}}, {})
    assert s.llm.user_template == "TEXT: {{text}}"  # default used
    tab = LlmTab(s)
    assert not tab.notice.isHidden()
    assert "old {lang}/{text} syntax" in tab.notice.text()


class _FakeWorker:
    """llama worker admin client double: GET /status, GET /models,
    POST /models/load, DELETE /models/unload (llm_worker.LlamaWorkerClient)."""

    def __init__(self, e, calls, state):
        self.e, self.calls, self.state = e, calls, state

    def worker_status(self):
        from src.clients.llm_worker import parse_worker_status

        self.calls.append(("status", self.e.node))
        return parse_worker_status(
            {
                "model": dict(self.state),
                "app_sessions": 1,
                "django_polling": "paused",
            }
        )

    def worker_models(self):
        self.calls.append(("models", self.e.node, self.e.credential.value))
        return [{"name": "Qwen3.5-4B.Q4_K_M.gguf", "size_bytes": 2_700_000_000}]

    def load_worker_model(self, *, timeout_s=None, **kwargs):
        self.calls.append(("load", self.e.node, kwargs))
        if kwargs.get("repo_id") == "bad/repo":
            from src.clients import ServiceError

            raise ServiceError("llm", "http", "HTTP 500: Failed to load model: 404")
        name = kwargs.get("model_name") or kwargs["filename"]
        path = name if kwargs.get("model_name") else f"hf:{kwargs['repo_id']}/{name}"
        source = "local" if kwargs.get("model_name") else "huggingface"
        self.state.update(loaded=True, path=path, source_type=source, load_error=None)
        return {"status": "loaded", "model": path}

    def unload_worker_model(self, *, timeout_s=None):
        self.calls.append(("unload", self.e.node))
        self.state["loaded"] = False
        return {"status": "unloaded", "model": self.state["path"]}

    def close(self):
        pass


def _worker_tab(calls, state):
    from src.clients import Credential, Endpoint
    from src.ui.widgets.service_tabs import Background, LlmTab
    from src.ui.widgets.settings_dialog import current_settings

    eps = [
        Endpoint(
            "llm", "node-a", "http://127.0.0.1:8080", Credential("t-l"), local=True
        ),
        Endpoint("llm", "NODE-B", "http://192.0.2.2:8080", Credential("t-r")),
    ]
    return LlmTab(
        current_settings(),
        eps,
        lambda e: _FakeWorker(e, calls, state),
        Background(sync=True),
    )


def test_llm_tab_worker_choice_and_its_model_files(app, cfg):
    """Remote workers are listed; the model panel reads GET /status and
    GET /models of the chosen worker with that worker's token."""
    calls = []
    state = {"loaded": True, "path": "Qwen3.5-4B.Q4_K_M.gguf", "source_type": "local"}
    tab = _worker_tab(calls, state)
    assert [tab.use.itemData(i) for i in range(tab.use.count())] == [
        None,
        "node-a",
        "NODE-B",
    ]
    panel = tab.worker_model
    assert "черги Django" in panel.warning.text()  # shared warning
    assert not panel.load_model_button.isEnabled()  # nothing read yet
    tab.use.setCurrentIndex(2)
    panel.refresh()
    assert ("models", "NODE-B", "t-r") in calls
    assert panel.local_model.currentData() == "Qwen3.5-4B.Q4_K_M.gguf"
    assert "2.7 GB" in panel.local_model.currentText()
    text = panel.model_state.text()
    assert "Qwen3.5-4B.Q4_K_M.gguf" in text and "готова" in text
    assert "черга Django: на паузі" in text
    assert panel.load_model_button.isEnabled()
    assert panel.unload_model_button.isEnabled()
    assert tab.values()["services.use.llm"] == "NODE-B"
    assert not any(k == "services.llm.model" for k in tab.values())
    tab.use.setCurrentIndex(1)  # another worker: its state is unknown
    assert panel.local_model.count() == 0 and "невідомий" in panel.model_state.text()


def test_llm_tab_loads_local_and_hf_models_and_unloads(app, cfg):
    calls = []
    state = {"loaded": False, "path": "Qwen3.5-4B.Q4_K_M.gguf", "source_type": "local"}
    tab = _worker_tab(calls, state)
    panel = tab.worker_model
    panel.refresh()
    assert "не завантажена" in panel.model_state.text()
    assert not panel.unload_model_button.isEnabled()
    panel.load_model()
    assert ("load", "node-a", {"model_name": "Qwen3.5-4B.Q4_K_M.gguf"}) in calls
    assert "завантажено: Qwen3.5-4B.Q4_K_M.gguf" in panel.status.text()
    panel.hf_repo.setText("IndexTeam/Index-Translate-2B-GGUF")
    panel.hf_file.setText("Index-Translate-2B.Q8_0.gguf")
    panel.load_model()
    assert calls[-3][0] == "load" and calls[-3][2] == {
        "repo_id": "IndexTeam/Index-Translate-2B-GGUF",
        "filename": "Index-Translate-2B.Q8_0.gguf",
    }
    assert "Index-Translate-2B.Q8_0.gguf" in panel.model_state.text()
    assert "Hugging Face" in panel.model_state.text()
    assert not panel.busy() and not panel.poll_timer.isActive()
    panel.unload_model()
    assert "модель вивантажено" in panel.status.text()
    assert "не завантажена" in panel.model_state.text()


def test_llm_tab_load_error_is_shown(app, cfg):
    calls = []
    state = {
        "loaded": False,
        "path": "Qwen3.5-4B.Q4_K_M.gguf",
        "source_type": "local",
        "load_error": "out of memory",
    }
    tab = _worker_tab(calls, state)
    panel = tab.worker_model
    panel.refresh()
    assert "помилка завантаження: out of memory" in panel.model_state.text()
    panel.hf_repo.setText("bad/repo")
    panel.load_model()
    assert "не вдалося завантажити модель" in panel.status.text()
    assert "Failed to load model: 404" in panel.status.text()
    assert panel.load_model_button.isEnabled()  # can retry


def test_llm_tab_polls_status_while_loading(app, cfg):
    """POST /models/load blocks until the model is in memory (no progress
    from the worker): elapsed time + polled /status meanwhile."""
    from src.ui.widgets.service_tabs import Background

    calls = []
    state = {"loaded": True, "path": "a.gguf", "source_type": "local"}
    tab = _worker_tab(calls, state)
    panel = tab.worker_model
    panel.refresh()
    pending = []

    class Deferred(Background):
        def run(self, fn, cb):
            pending.append((fn, cb))

    panel._bg = Deferred(sync=True)
    panel.load_model()
    assert panel.busy() and panel.poll_timer.isActive()
    assert not panel.load_model_button.isEnabled()
    assert "завантаження Qwen3.5-4B.Q4_K_M.gguf" in panel.status.text()
    state["loaded"] = False  # the worker dropped the old model, loads the new
    panel._tick()
    fn, cb = pending.pop()
    cb(True, fn())
    assert "не завантажена" in panel.model_state.text()
    fn, cb = pending.pop()  # the load answers
    panel._bg = Background(sync=True)
    cb(True, fn())
    assert not panel.busy() and not panel.poll_timer.isActive()
    assert "готова" in panel.model_state.text()


def test_asr_tab_template_and_preview(app):
    from src.ui.widgets.service_tabs import AsrTab, Background

    s = resolve_edge_settings({"services": {"source_language": "uk"}}, {})
    assert s.asr.prompt == ""
    tab = AsrTab(s, [], lambda e: None, Background(sync=True))
    assert tab.preview.toPlainText().startswith("(без prompt)")
    tab.prompt.setPlainText("NixOS, Kubernetes ({{source_lang}}).")
    assert tab.preview.toPlainText() == (
        "NixOS, Kubernetes (Ukrainian).\n[+ уже розпізнаний текст стріму]"
    )
    tab.prompt.setPlainText("{{previous_text}}")  # rt-asr adds it itself now
    assert "unknown placeholder(s) previous_text" in tab.preview.toPlainText()
    tab.prompt.setPlainText("")
    assert tab.values() == {"services.asr.prompt": ""}


def test_node_editor_controls_follow_schema(app):
    from PySide6.QtWidgets import QCheckBox, QComboBox, QListWidget, QSpinBox

    from src.ui.widgets.service_tabs import Background, ServiceConfigPanel

    client = FakeServiceClient()
    panel = ServiceConfigPanel(
        "asr",
        [_ep("node-a", "http://127.0.0.1:8091", True)],
        lambda e: client,
        Background(sync=True),
    )
    panel.load()
    ed = panel.editors
    assert isinstance(ed["model"].widget, QComboBox)
    assert isinstance(ed["language"].widget, QComboBox)
    assert ed["language"].widget.currentText() == "auto / не задано"
    assert ed["language"].read() is None
    assert isinstance(ed["languages"].widget, QListWidget)
    assert isinstance(ed["vad_filter"].widget, QCheckBox)
    beam = ed["beam_size"].widget
    assert isinstance(beam, QSpinBox) and (beam.minimum(), beam.maximum()) == (1, 10)
    model = ed["model"].widget
    ids = [model.itemData(i) for i in range(model.count())]
    assert "whisper-medium" in ids and "whisper-tiny" in ids  # full catalog
    lang = ed["language"].widget
    lang.setCurrentIndex(lang.findData("uk"))
    assert panel.changes() == {"language": "uk"}
    assert "схему" not in panel.status.text()


def test_node_editor_without_schema_says_so(app):
    from src.ui.widgets.service_tabs import Background, ServiceConfigPanel

    client = FakeServiceClient()
    del client.config["schema"]
    panel = ServiceConfigPanel(
        "asr",
        [_ep("node-a", "http://127.0.0.1:8091", True)],
        lambda e: client,
        Background(sync=True),
    )
    panel.load()
    assert "не публікує схему" in panel.status.text()


def test_llm_tab_has_no_pause_setting(app):
    from src.ui.widgets.service_tabs import LlmTab

    tab = LlmTab(resolve_edge_settings({}, {}))
    assert not hasattr(tab, "end_silence_ms")
    assert "одиниця йде в переклад одразу" in tab.preview.toPlainText()
    assert not any(k.startswith("segmentation.") for k in tab.values())


def test_status_panel_shows_stage_timing(app):
    panel = ServiceStatusPanel()
    panel.update_status(
        {
            "timing": {
                "seq": 7,
                "commit_ms": 1100.0,
                "llm_ms": 400.0,
                "llm_total_ms": 900.0,
                "tts_ms": 4700.0,
                "e2e_ms": 8900.0,
            },
            "queues": {"units": 0, "llm": 1, "tts": 2, "playback": 0},
            "backpressure": {"llm": 0, "tts": 3, "playback": 0},
            "phonetic_timeout": 2,
            "health": {},
        }
    )
    text = panel._timing.text()
    assert (
        "Одиниця #7: фіксація 1100 мс · LLM 400 мс (усього 900) · TTS 4700 мс" in text
    )
    assert "з них: фонетика не встигла: 2" in text
    assert "кінець мовлення → звук 8900 мс" in text
    assert "черги: llm 1, tts 2" in text and "не встигає: tts ×3" in text


_TABS = []  # keep the tabs alive: the panel's widgets die with them


def _asr_panel(client):
    from src.ui.widgets.service_tabs import AsrTab, Background

    tab = AsrTab(
        resolve_edge_settings({}, {}),
        [_ep("node-a", "http://127.0.0.1:8091", True)],
        lambda e: client,
        Background(sync=True),
    )
    _TABS.append(tab)
    return tab.service


def test_service_panel_shows_actual_model_not_configured(app):
    client = FakeServiceClient()
    # owner picked large-v3, the service still runs turbo after a failed load
    client.config["values"]["model"] = "whisper-large-v3"
    client.model_state = {
        "id": "whisper-large-v3-turbo",
        "state": "error",
        "error": "CUDA failed with error out of memory",
    }
    panel = _asr_panel(client)
    assert not panel.load_model_button.isEnabled()  # state unknown yet
    panel.load()
    text = panel.model_state.text()
    assert "<b>whisper-large-v3-turbo</b>" in text
    assert "CUDA failed with error out of memory" in text and "#c00000" in text
    assert "у налаштуваннях: whisper-large-v3, але фактично" in text
    assert panel.memory.text() == "RAM 2.7 ГБ · swap 5.6 ГБ · VRAM немає"
    # error: both explicit actions available
    assert panel.load_model_button.isEnabled()
    assert panel.unload_model_button.isEnabled()


def test_service_panel_load_unload_buttons_and_polling(app):
    client = FakeServiceClient()
    panel = _asr_panel(client)
    panel.load()
    assert panel.unload_model_button.isEnabled()
    assert not panel.load_model_button.isEnabled()  # ready already
    panel.unload_model()
    assert client.actions == ["unload"]
    assert "не завантажена" in panel.model_state.text()
    assert panel.load_model_button.isEnabled()
    assert not panel.poll_timer.isActive()
    panel.load_model()
    assert client.actions == ["unload", "load"]
    # downloading: progress shown, everything disabled, /status polled
    assert "завантажується з мережі 1/4 МБ (25%)" in panel.model_state.text()
    assert panel.busy() and panel.poll_timer.isActive()
    for b in (panel.load_model_button, panel.unload_model_button, panel.apply_button):
        assert not b.isEnabled()
    client.model_state = {"id": "whisper-small", "state": "ready", "error": None}
    panel.refresh_state()  # the timer's tick
    assert "готова (cpu)" in panel.model_state.text()
    assert not panel.poll_timer.isActive() and panel.apply_button.isEnabled()


def test_service_panel_status_failure_is_shown(app):
    client = FakeServiceClient()

    def boom():
        raise RuntimeError("asr: unreachable")

    client.get_status = boom
    panel = _asr_panel(client)
    panel.load()
    assert "стан моделі недоступний: asr: unreachable" in panel.model_state.text()
    assert not panel.load_model_button.isEnabled()


def test_status_panel_per_instance_model_state_and_counters(app):
    panel = ServiceStatusPanel()
    panel.update_status(
        {
            "choices": {
                "asr": [{"node": "node-a", "url": "http://c:8091", "local": False}]
            },
            "health": {
                "asr": [
                    {
                        "url": "http://c:8091",
                        "connected": True,
                        "ready": False,
                        "model": "whisper-distil-large-v3.5",
                        "state": "error",
                        "model_error": "CUDA out of memory",
                        "memory": {"rss_mb": 2800, "swap_mb": 5700, "vram_mb": 1600},
                        "dropped": {"hallucination": 4},
                    },
                    {"url": "http://x:8091", "connected": False, "error": "timeout"},
                ],
            },
            "llm_rejected": 2,
            "asr_no_words": 5,
            "playback_short": 1,
        }
    )
    asr = panel._details["asr"].text()
    assert "node-a: модель: <b>whisper-distil-large-v3.5</b>" in asr
    assert "помилка: CUDA out of memory" in asr
    assert "VRAM 1.6 ГБ" in asr and "відкинуто сервісом: hallucination 4" in asr
    assert "http://x:8091" in asr and "недоступний (timeout)" in asr
    stats = panel._timing.text()
    assert "відкинуто LLM-відповідей (не переклад): 2" in stats
    assert "ASR без слів: 5" in stats
    assert "відтворень, коротших за аудіо: 1" in stats


def test_pipeline_events_described_and_deduplicated():
    from src.ui.controller.ui_controller import PipelineEventLog

    now = [0.0]
    log = PipelineEventLog(clock=lambda: now[0])
    rejected = {
        "status": "translation_rejected",
        "reason": "length",
        "original_text": "Dzień dobry",
        "output": "I don't see any transcript",
    }
    level, msg = log.lines(rejected)
    assert level == "WARN"
    assert msg == (
        "Переклад відкинуто (length): «Dzień dobry» → «I don't see any transcript»"
    )
    err = {"status": "error", "service": "asr", "kind": "not_ready", "error": "x"}
    level, msg = log.lines(err)
    assert level == "ERROR" and msg.startswith("ASR: модель не завантажена")
    assert log.lines(err) is None  # repeated within the window: counted
    now[0] = 11.0
    assert log.lines(err)[1].endswith("(ще ×1 за 10 с)")
    assert log.lines({"status": "timing", "timing": {}}) is None
    warm = {
        "status": "warmup",
        "kind": "llm",
        "warmup": {"url": "http://w", "error": "x", "ms": 5.0},
    }
    assert log.lines(warm) == ("WARN", "Прогрів LLM на http://w не вдався (5.0 мс): x")


def test_main_window_logs_pipeline_events(app, cfg):
    from unittest.mock import MagicMock

    ctl = MagicMock()
    ctl.get_input_devices.return_value = []
    ctl.get_output_devices.return_value = []
    win = _window(ctl)
    ctl.set_pipeline_event_callback.assert_called_once()
    emit = ctl.set_pipeline_event_callback.call_args[0][0]
    emit({"status": "error", "service": "tts", "kind": "not_ready"})
    app.processEvents()
    assert (
        "ERROR: TTS: модель не завантажена" in win.status_logger.log_view.toPlainText()
    )
    # «прогрів…» in the status line until every service is warm
    win.is_translating = True
    emit({"status": "warmup_state", "ready": False, "pending": ["asr", "llm"]})
    app.processEvents()
    assert (
        win.status_logger.status_area.text()
        == "Translation active - прогрів… (ASR, LLM)"
    )
    emit({"status": "warmup_state", "ready": True, "ms": 900.0, "failed": []})
    app.processEvents()
    assert win.status_logger.status_area.text() == "Translation active"
    assert "Усе прогріто за 900.0 мс" in win.status_logger.log_view.toPlainText()


def test_save_values_persists_only_overrides(app, cfg):
    from src.core.prompt import DEFAULT_SYSTEM_PROMPT
    from src.ui.widgets.settings_dialog import save_values

    default = resolve_edge_settings({}, {})
    # a stale copy of a default in the user file is dropped on the next save
    cfg.set("services.llm.temperature", default.llm.temperature)
    cfg.save()
    settings = save_values(
        {
            "services.llm.temperature": default.llm.temperature,
            "services.llm.system_prompt": DEFAULT_SYSTEM_PROMPT,
            "services.llm.context_pairs": 7,
        }
    )
    assert _saved(cfg) == {"services": {"llm": {"context_pairs": 7}}}
    assert settings.llm.context_pairs == 7
    save_values({"services.llm.context_pairs": default.llm.context_pairs})
    assert _saved(cfg) == {}


def test_dialog_accept_writes_no_defaults(app, cfg):
    from src.ui.widgets.settings_dialog import current_settings

    SettingsDialog(current_settings(), services=[]).accept()
    assert _saved(cfg) == {}


class FakePhoneticServiceClient(FakeServiceClient):
    """rt-phonetic admin API: one model of one language at a time."""

    def __init__(self, model="uk-wav2vec2-stress"):
        super().__init__()
        from src.services.phonetic.settings import PhoneticSettings

        self.config = {
            "schema": PhoneticSettings.field_schema(),
            "values": {"model": model, "max_upload_mb": 20},
            "source": {},
            "version": 1,
        }
        self.model_state = {"id": model, "state": "ready", "error": None}

    def models(self):
        return {
            "models": [
                {
                    "id": "uk-wav2vec2-stress",
                    "cached": True,
                    "size": 1262 * 10**6,
                    "language": "uk",
                },
                {
                    "id": "pl-wav2vec2",
                    "cached": False,
                    "size": 1262 * 10**6,
                    "language": "pl",
                },
            ],
            "current": self.config["values"]["model"],
        }

    def update_config(self, values, version, reset=(), *, timeout_s=None):
        if "model" in values:  # the service reloads: one model at a time
            self.model_state = {"id": values["model"], "state": "ready", "error": None}
        return super().update_config(values, version, reset, timeout_s=timeout_s)


def _phonetic_tab(client, source_language):
    from src.ui.widgets.service_tabs import Background, PhoneticTab

    tab = PhoneticTab(
        resolve_edge_settings({"services": {"source_language": source_language}}, {}),
        [_ep("node-a", "http://127.0.0.1:8092", True, "phonetic")],
        lambda e: client,
        Background(sync=True),
    )
    _TABS.append(tab)
    return tab


def test_phonetic_tab_shows_its_model_and_language(app):
    client = FakePhoneticServiceClient()
    tab = _phonetic_tab(client, "uk")
    tab.service.load()
    model = tab.service.editors["model"].widget
    labels = [model.itemText(i) for i in range(model.count())]
    assert labels[0] == "uk-wav2vec2-stress [uk] (кеш)"
    assert "uk-wav2vec2-stress (мова «uk»)" in tab.language_hint.text()
    assert not tab.switch_button.isVisible() and tab._target is None


def test_phonetic_tab_other_language_offers_explicit_switch(app):
    client = FakePhoneticServiceClient()
    tab = _phonetic_tab(client, "pl")
    tab.service.load()
    hint = tab.language_hint.text()
    assert "«pl»: фонетика недоступна для цієї мови" in hint
    assert tab._target == "pl-wav2vec2"
    assert client.posted == []  # nothing switched by itself
    tab.switch_model()
    assert client.posted[0][0] == {"model": "pl-wav2vec2"}
    # a language without any phonetic model
    tab.set_source_language("en")
    assert "Моделі фонетики для «en» немає" in tab.language_hint.text()


def test_recognized_panel_shows_sound_line_and_toggle(app):
    from src.ui.widgets.status_logger import StatusLogger

    log = StatusLogger()
    _TABS.append(log)
    log.add_recognized("Добрий день.", "добрий день")
    log.add_recognized("Раз.", None)
    log.add_recognized("Тиша.", "")
    text = log.recognized_view.toPlainText()
    assert "Добрий день.\n    Звук: добрий день" in text
    assert "Раз.\n    Звук: (без фонетики)" in text
    assert "Тиша.\n    Звук: (нічого не почула)" in text
    log.show_sound.setChecked(False)
    text = log.recognized_view.toPlainText()
    assert "Звук:" not in text and text.count("\n") == 2
    log.show_sound.setChecked(True)
    assert log.recognized_view.toPlainText().count("Звук:") == 3
    # the not-yet-translated tail is grey under the text, replaced each time
    log.set_tail("картки без")
    assert log.tail_label.text() == "картки без"
    assert "gray" in log.tail_label.styleSheet()
    log.set_tail("")
    assert log.tail_label.text() == ""


def test_llm_tab_lists_variables_and_active_prompt_pair(app, cfg):
    from src.ui.widgets.service_tabs import PROMPT_VARIABLES_HELP
    from src.ui.widgets.settings_dialog import current_settings

    for var in ("{{text}}", "{{sound_text}}", "{{source_lang}}", "{{target_lang}}"):
        assert var in PROMPT_VARIABLES_HELP
    dlg = SettingsDialog(current_settings(), services=[])
    active = dlg.llm_tab.active_prompts
    assert "«Зі звуком»" in active.text()
    box = dlg.endpoints_tab.use["phonetic"]
    box.setCurrentIndex(box.findData("off"))
    assert "«Лише whisper»" in active.text() and "вимкнено" in active.text()
    # the dialog's «Мова» re-checks the Фонетика tab's hint
    lang = dlg.endpoints_tab.source_language
    lang.setCurrentText("pl")
    assert dlg.phonetic_tab.source_language == "pl"


def test_record_session_toggle_saves_and_applies(app, cfg):
    """«Записувати сесію для аналізу»: off by default, the toggle persists
    services.record_session and hands the settings to the backend."""
    from unittest.mock import MagicMock

    ctl = MagicMock()
    ctl.get_input_devices.return_value = []
    ctl.get_output_devices.return_value = []
    ctl.get_status.return_value = {"running": False}
    win = _window(ctl)
    assert not win.record_check.isChecked()
    win.record_check.setChecked(True)
    assert _saved(cfg)["services"]["record_session"] is True
    _wait(app, lambda: ctl.reconfigure_services.called)
    (settings,), _ = ctl.reconfigure_services.call_args
    assert settings.record_session is True


def _filled_logger(monkeypatch, n=60):
    """StatusLogger with ``n`` recognized (with sound) and ``n`` translated
    entries at the same fake times, laid out at a fixed size."""
    from src.ui.widgets import status_logger as sl

    # each recognized entry and its translation share one second
    times = iter(f"10:{i // 120:02d}:{i // 2 % 60:02d}" for i in range(10_000))
    monkeypatch.setattr(sl, "_now", lambda: next(times))
    log = sl.StatusLogger()
    log.resize(800, 500)
    log.show()
    for i in range(n):
        log.add_recognized(f"фраза {i}", f"звук {i}")
        log.add_translated(f"phrase {i}")
    QApplication.processEvents()
    return sl, log


def test_status_logger_recognized_and_translated_scroll_together(app, monkeypatch):
    sl, log = _filled_logger(monkeypatch)
    rec, tr = log.recognized_view, log.translated_view
    assert sl._at_bottom(rec) and sl._at_bottom(tr)

    # scroll the recognized panel up to entry 20 -> translated follows to 20
    target = sl._block_at_or_after(
        rec, sl._entry_time(rec.document().findBlockByNumber(40))
    )
    rec.verticalScrollBar().setValue(target.firstLineNumber())
    QApplication.processEvents()
    ts = sl._entry_time(sl._top_block(rec))
    assert ts is not None
    assert sl._entry_time(sl._top_block(tr)) == ts

    # and the other way round
    tr.verticalScrollBar().setValue(5)
    QApplication.processEvents()
    assert sl._entry_time(sl._top_block(rec)) == sl._entry_time(sl._top_block(tr))
    log.close()


def test_status_logger_keeps_history_position_on_new_text(app, monkeypatch):
    sl, log = _filled_logger(monkeypatch)
    rec, tr = log.recognized_view, log.translated_view
    rec.verticalScrollBar().setValue(0)
    QApplication.processEvents()
    log.add_recognized("нова", None)
    log.add_translated("new")
    QApplication.processEvents()
    assert rec.verticalScrollBar().value() == 0
    assert not sl._at_bottom(tr)

    # back at the bottom -> new text is followed again
    sl._to_bottom(rec)
    QApplication.processEvents()
    log.add_recognized("ще", None)
    log.add_translated("more")
    QApplication.processEvents()
    assert sl._at_bottom(rec) and sl._at_bottom(tr)
    log.close()


def test_status_logger_panels_share_one_style(app):
    from src.ui.widgets.status_logger import PANEL_STYLE, StatusLogger

    log = StatusLogger()
    assert log.styleSheet() == PANEL_STYLE
    assert "#f0f0f0" not in log.status_area.styleSheet()
    assert log.status_area.objectName() == "statusLine"
    for view in (log.recognized_view, log.translated_view, log.log_view):
        assert view.styleSheet() == ""


def test_main_window_input_level_follows_mic_while_translating(app):
    from unittest.mock import MagicMock

    from src.ui.widgets.main_window import LEVEL_REFRESH_MS

    ctl = MagicMock()
    ctl.get_audio_levels.return_value = {"input": 0.42, "output": 0.0}
    win = _window(ctl)
    assert win.level_timer.interval() == LEVEL_REFRESH_MS <= 100
    win.is_translating = True
    win._refresh_input_level()
    assert win.input_level.value() == 42
    ctl.get_audio_levels.return_value = {"input": 0.1, "output": 0.73}
    win._refresh_input_level()
    assert win.output_level.value() == 73
    win.is_translating = False
    win._refresh_input_level()
    assert win.input_level.value() == 0 and win.output_level.value() == 0


def test_status_logger_system_log_folds(app):
    from src.ui.widgets.status_logger import StatusLogger

    log = StatusLogger()
    log.show()
    assert not log.log_view.isVisible()  # folded by default
    assert log.status_area.isVisible()  # the status line stays
    log.log_toggle.click()
    assert log.log_view.isVisible() and log.log_toggle.isChecked()
    log.set_log_expanded(False)
    assert not log.log_view.isVisible() and not log.log_toggle.isChecked()
    log.add_info("still logged while folded")
    assert "still logged while folded" in log.log_view.toPlainText()
    log.close()


def test_settings_tabs_scroll_instead_of_overlapping(app):
    from PySide6.QtWidgets import QScrollArea, QTabWidget

    from src.ui.widgets.settings_dialog import DIALOG_SIZE

    dlg = SettingsDialog(resolve_edge_settings({}, {}), services=[])
    tabs = dlg.findChild(QTabWidget)
    assert all(isinstance(tabs.widget(i), QScrollArea) for i in range(tabs.count()))
    # the dialog fits a laptop screen; the LLM tab scrolls inside it
    assert dlg.minimumSizeHint().height() < DIALOG_SIZE[1]
    tabs.setCurrentIndex(tabs.indexOf(tabs.widget(3)))
    dlg.show()
    QApplication.processEvents()
    llm = dlg.llm_tab
    for top, below in (
        (llm.system_prompt, llm.user_template),
        (llm.sound_system_prompt, llm.sound_user_template),
    ):
        assert top.height() == top.maximumHeight()  # not squeezed
        assert top.geometry().bottom() < below.geometry().top()
    dlg.close()
