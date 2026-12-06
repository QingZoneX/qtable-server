import json
from dataclasses import asdict
from types import SimpleNamespace

import httpx
import pytest
from openai import AsyncOpenAI
from pydantic import BaseModel
from pydantic_ai import Agent

from pydantic_ai.profiles.openai import OpenAIModelProfile

from app.services.deepseek_helper import (
    _build_current_flash_profile,
    build_deepseek_model,
    is_deepseek_model,
    is_deepseek_v4_model,
)


def test_current_deepseek_flash_is_v4_family():
    assert is_deepseek_v4_model("deepseek-flash")
    assert is_deepseek_v4_model(" DEEPSEEK-FLASH ")


def test_current_deepseek_flash_gets_v4_profile():
    model = build_deepseek_model(
        api_key="test-key",
        model_name="deepseek-flash",
    )

    profile = model.profile
    if isinstance(profile, dict):
        assert profile['supports_thinking'] is True
        assert profile['openai_chat_thinking_field'] == 'reasoning_content'
        assert profile['openai_chat_send_back_thinking_parts'] == 'field'
        assert profile['supports_forced_tool_choice'] is False
    else:
        assert profile.supports_thinking is True
        assert profile.openai_chat_thinking_field == 'reasoning_content'
        assert profile.openai_chat_send_back_thinking_parts == 'field'
        assert profile.openai_supports_tool_choice_required is False


def test_flash_override_preserves_provider_defaults_without_mutation():
    original = OpenAIModelProfile(
        supports_thinking=False,
        openai_supports_tool_choice_required=True,
        openai_chat_thinking_field="reasoning_content",
        openai_chat_send_back_thinking_parts="field",
        openai_supports_strict_tool_definition=False,
    )
    before = dict(original) if isinstance(original, dict) else asdict(original)
    provider = SimpleNamespace(model_profile=lambda name: original)

    updated = _build_current_flash_profile(provider, " DEEPSEEK-FLASH ")

    assert updated is not original
    if isinstance(original, dict):
        assert original == before
        expected = dict(before)
        expected.pop('openai_supports_tool_choice_required', None)
        expected.update(supports_thinking=True, supports_forced_tool_choice=False)
        assert updated == expected
    else:
        assert asdict(original) == before
        assert asdict(updated) == {
            **before,
            'supports_thinking': True,
            'openai_supports_tool_choice_required': False,
        }
    assert _build_current_flash_profile(provider, "deepseek-v4-flash") is original


def test_legacy_v4_aliases_remain_supported():
    assert is_deepseek_v4_model("deepseek-v4-flash")
    assert is_deepseek_v4_model("deepseek-v4-flash-vision-exp")
    assert is_deepseek_v4_model("deepseek-v4-pro")


def test_legacy_non_v4_models_are_not_v4_family():
    assert not is_deepseek_v4_model("deepseek-chat")
    assert not is_deepseek_v4_model("deepseek-reasoner")
    assert is_deepseek_model("deepseek-chat")
    assert is_deepseek_model("deepseek-reasoner")


@pytest.mark.asyncio
async def test_flash_structured_output_does_not_force_tool_choice():
    """Exercise the actual SDK request serialization without a live API key."""
    class Result(BaseModel):
        answer: str

    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append(payload)
        assert payload['tool_choice'] == 'auto'
        assert payload['tools']
        tool_name = payload['tools'][0]['function']['name']
        return httpx.Response(200, json={
            'id': 'chatcmpl-test',
            'object': 'chat.completion',
            'created': 1,
            'model': 'deepseek-flash',
            'choices': [{
                'index': 0,
                'finish_reason': 'tool_calls',
                'message': {
                    'role': 'assistant',
                    'content': None,
                    'tool_calls': [{
                        'id': 'call_test',
                        'type': 'function',
                        'function': {'name': tool_name, 'arguments': '{"answer":"ok"}'},
                    }],
                },
            }],
            'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2},
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http_client:
        async with AsyncOpenAI(
            api_key='test-key', base_url='https://example.invalid/v1',
            http_client=http_client, max_retries=0,
        ) as client:
            model = build_deepseek_model('test-key', 'deepseek-flash', openai_client=client)
            result = await Agent(model, output_type=Result, end_strategy='early').run('Return ok')
    assert result.output.answer == 'ok'
    assert len(requests) == 1
