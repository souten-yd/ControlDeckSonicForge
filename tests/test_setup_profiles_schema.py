"""目的: 画面の「ここで入れる」（SetupGate）が送る profile を、設定の API が受けること。

根拠: 0.10.0 では SetupApplyRequest の profile に tts-irodori・sfx-moss が無く、ボタンが 422 で
断られた（2026-12-08、リーダーの確認で発見）。setup.PROFILE_COMPONENTS にある名前は全部受ける。
"""
from sonicforge import setup
from sonicforge.schemas import SetupApplyRequest


def test_every_setup_profile_is_accepted_by_the_api():
    for name in setup.PROFILE_COMPONENTS:
        assert SetupApplyRequest(profile=name).profile == name


def test_gate_payload_for_irodori_is_accepted():
    body = SetupApplyRequest.model_validate({"profile": "tts-irodori", "components": [], "accepted_terms": []})
    assert setup.PROFILE_COMPONENTS[body.profile] == ["tts-irodori"]
