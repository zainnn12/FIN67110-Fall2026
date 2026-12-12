import json
from unittest.mock import Mock

import pytest
from requests import ReadTimeout

import research_roles
from research_roles import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_OPENAI_MODEL,
    DEFAULT_PURDUE_MODEL,
    GeminiRoleClient,
    PurdueRoleClient,
    RoleWorkflowError,
    build_role_client,
)


REQUEST = {"task": "Check a claim.", "context": {"claim": "example"}, "expected_output": {}}
SCHEMA = {
    "type": "object",
    "properties": {"analysis": {"type": "string"}},
    "required": ["analysis"],
    "additionalProperties": False,
}


def call_verifier(client):
    return client.call(
        role="Verifier",
        instructions="Use only the supplied evidence.",
        request=REQUEST,
        schema_name="test_verifier",
        output_schema=SCHEMA,
    )


def gemini_response(answer, finish_reason="STOP"):
    response = Mock(status_code=200)
    response.json.return_value = {"candidates": [{
        "finishReason": finish_reason,
        "content": {"parts": [
            {"text": "internal thought", "thought": True},
            {"text": answer},
        ]},
    }]}
    return response


def purdue_response(answer):
    response = Mock(status_code=200)
    response.json.return_value = {"choices": [{
        "finish_reason": "stop",
        "message": {"content": answer},
    }]}
    return response


def test_gemini_sends_structured_request_without_openai(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("AI_PROVIDER=gemini\nGEMINI_API_KEY=test-gemini-key\n")
    openai = Mock(side_effect=AssertionError("An OpenAI client was constructed"))
    monkeypatch.setattr(research_roles, "OpenAIRoleClient", openai)
    post = Mock(return_value=gemini_response('{"analysis": "supported"}'))
    monkeypatch.setattr("requests.post", post)

    client = build_role_client(tmp_path)
    assert call_verifier(client) == {"analysis": "supported"}
    assert client.provider == "gemini"
    assert client.model == DEFAULT_GEMINI_MODEL
    assert post.call_count == 1
    url = post.call_args.args[0]
    options = post.call_args.kwargs
    assert url == f"https://generativelanguage.googleapis.com/v1beta/models/{DEFAULT_GEMINI_MODEL}:generateContent"
    assert options["headers"] == {"x-goog-api-key": "test-gemini-key"}
    assert options["allow_redirects"] is False
    body = options["json"]
    assert body["systemInstruction"]["parts"][0]["text"] == "Use only the supplied evidence."
    assert json.loads(body["contents"][0]["parts"][0]["text"]) == REQUEST
    assert body["generationConfig"] == {"responseMimeType": "application/json", "responseJsonSchema": SCHEMA}
    openai.assert_not_called()


def test_selected_provider_requires_its_key_and_uses_model_override(tmp_path):
    env = tmp_path / ".env"
    env.write_text("AI_PROVIDER=gemini\nAPI_KEY=test-openai-key\n")
    with pytest.raises(RoleWorkflowError, match="GEMINI_API_KEY is missing"):
        build_role_client(tmp_path)

    env.write_text("AI_PROVIDER=gemini\nGEMINI_API_KEY=test-key\nGEMINI_MODEL=gemini-test\n")
    assert build_role_client(tmp_path).model == "gemini-test"
    assert build_role_client(tmp_path, "gemini-override").model == "gemini-override"


def test_openai_is_still_the_default(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("API_KEY=test-openai-key\n")
    constructor = Mock()
    monkeypatch.setattr(research_roles, "OpenAIRoleClient", constructor)
    build_role_client(tmp_path)
    constructor.assert_called_once_with("test-openai-key", DEFAULT_OPENAI_MODEL)


def test_purdue_uses_only_its_key_and_sends_the_role_schema(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("AI_PROVIDER=purdue\nGEMINI_API_KEY=test-gemini-key\nAPI_KEY=test-openai-key\n")
    with pytest.raises(RoleWorkflowError, match="GENAI_API_KEY is missing"):
        build_role_client(tmp_path)

    with env.open("a") as stream:
        stream.write("GENAI_API_KEY=test-purdue-key\n")
    post = Mock(return_value=purdue_response('{"analysis": "supported"}'))
    monkeypatch.setattr("requests.post", post)

    client = build_role_client(tmp_path)
    assert client.provider == "purdue"
    assert call_verifier(client) == {"analysis": "supported"}
    post.assert_called_once_with(
        "https://genai.rcac.purdue.edu/api/chat/completions",
        headers={"Authorization": "Bearer test-purdue-key"},
        json={
            "model": DEFAULT_PURDUE_MODEL,
            "messages": [
                {"role": "system", "content": "Use only the supplied evidence."},
                {"role": "user", "content": json.dumps(REQUEST)},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "test_verifier", "schema": SCHEMA},
            },
            "stream": False,
        },
        timeout=(10, 180),
        allow_redirects=False,
    )


def test_purdue_handles_documented_null_response(monkeypatch):
    response = Mock(status_code=200)
    response.json.return_value = None
    monkeypatch.setattr("requests.post", Mock(return_value=response))
    with pytest.raises(RoleWorkflowError, match="empty Purdue GenAI response"):
        call_verifier(PurdueRoleClient("test-purdue-key"))


def test_purdue_accepts_a_complete_json_object_inside_one_fence(monkeypatch):
    post = Mock(return_value=purdue_response('```json\n{"analysis": "supported"}\n```'))
    monkeypatch.setattr("requests.post", post)
    assert call_verifier(PurdueRoleClient("test-purdue-key")) == {"analysis": "supported"}
    assert post.call_count == 1


def test_purdue_default_research_call_uses_low_reasoning(monkeypatch):
    post = Mock(return_value=purdue_response('{"analysis": "supported"}'))
    monkeypatch.setattr("requests.post", post)
    client = PurdueRoleClient("test-purdue-key")
    assert client.call(
        role="Research Analyst",
        instructions="Use only the supplied evidence.",
        request=REQUEST,
        schema_name="test_research",
        output_schema=SCHEMA,
    ) == {"analysis": "supported"}
    assert post.call_args.kwargs["json"]["reasoning_effort"] == "low"


@pytest.mark.parametrize("first_reply", ('{"analysis":', '[]', '{}'))
def test_purdue_retries_only_the_role_when_structured_reply_is_unusable(monkeypatch, first_reply):
    post = Mock(side_effect=[
        purdue_response(first_reply),
        purdue_response('{"analysis": "supported"}'),
    ])
    monkeypatch.setattr("requests.post", post)
    assert call_verifier(PurdueRoleClient("test-purdue-key")) == {"analysis": "supported"}
    first, retry = [call.kwargs["json"] for call in post.call_args_list]
    assert retry["response_format"] == first["response_format"]
    assert retry["messages"][1] == first["messages"][1]
    assert retry["messages"][0]["content"].endswith("Return only JSON.")


def test_purdue_retries_a_length_limited_financial_report_with_more_output_room(monkeypatch):
    incomplete = purdue_response('{"analysis":')
    incomplete.json.return_value["choices"][0]["finish_reason"] = "length"
    post = Mock(side_effect=[incomplete, purdue_response('{"analysis": "supported"}')])
    monkeypatch.setattr("requests.post", post)
    result = PurdueRoleClient("test-purdue-key").call(
        role="Financial Analyst", instructions="Use the filing.", request=REQUEST,
        schema_name="financial_analyst_output", output_schema=SCHEMA,
    )
    assert result == {"analysis": "supported"}
    first, retry = [call.kwargs["json"] for call in post.call_args_list]
    assert (first["max_tokens"], retry["max_tokens"]) == (6_000, 10_000)
    assert first["messages"][1] == retry["messages"][1]
    assert first["response_format"] == retry["response_format"]


def test_purdue_retries_completed_reply_without_structured_content(monkeypatch):
    post = Mock(side_effect=[purdue_response(None), purdue_response('{"analysis": "supported"}')])
    monkeypatch.setattr("requests.post", post)
    assert call_verifier(PurdueRoleClient("test-purdue-key")) == {"analysis": "supported"}
    assert post.call_count == 2


def test_purdue_stops_after_one_structured_retry_and_keeps_reply_private(monkeypatch, capsys):
    post = Mock(return_value=purdue_response('private extra text {"analysis": "supported"}'))
    monkeypatch.setattr("requests.post", post)
    with pytest.raises(RoleWorkflowError, match="invalid JSON.*after one retry") as exc:
        call_verifier(PurdueRoleClient("test-purdue-key"))
    assert post.call_count == 2
    assert "private extra text" not in str(exc.value)
    assert "private extra text" not in capsys.readouterr().out


def test_purdue_retries_timed_out_role_with_same_request(monkeypatch):
    post = Mock(side_effect=[ReadTimeout(), purdue_response('{"analysis": "supported"}')])
    monkeypatch.setattr("requests.post", post)
    assert call_verifier(PurdueRoleClient("test-purdue-key")) == {"analysis": "supported"}
    assert post.call_count == 2
    assert post.call_args_list[0] == post.call_args_list[1]


def test_purdue_stops_after_two_timed_out_attempts(monkeypatch):
    post = Mock(side_effect=ReadTimeout("private provider detail"))
    monkeypatch.setattr("requests.post", post)
    with pytest.raises(RoleWorkflowError, match="timed out waiting for Purdue GenAI after two attempts") as exc:
        call_verifier(PurdueRoleClient("test-purdue-key"))
    assert post.call_count == 2
    assert "private provider detail" not in str(exc.value)


def test_purdue_context_error_reports_counts_without_raw_provider_text(monkeypatch):
    response = Mock(
        status_code=400,
        text="Input length (70930) exceeds model's maximum context length (65536). internal detail",
    )
    monkeypatch.setattr("requests.post", Mock(return_value=response))
    with pytest.raises(RoleWorkflowError, match="70,930 tokens.*65,536 tokens") as exc:
        call_verifier(PurdueRoleClient("test-purdue-key"))
    assert "internal detail" not in str(exc.value)


def test_quota_error_reports_status_without_response_body(monkeypatch):
    post = Mock(return_value=Mock(status_code=429, text="sensitive error body"))
    monkeypatch.setattr("requests.post", post)
    with pytest.raises(RoleWorkflowError, match="HTTP 429") as exc:
        call_verifier(GeminiRoleClient("test-key"))
    assert "sensitive error body" not in str(exc.value)
    assert post.call_count == 1


def test_invalid_gemini_key_error_identifies_the_setting_without_showing_the_key(monkeypatch):
    response = Mock(status_code=400)
    response.json.return_value = {"error": {
        "message": "The key test-key was rejected.",
        "status": "INVALID_ARGUMENT",
        "details": [{"reason": "API_KEY_INVALID"}],
    }}
    monkeypatch.setattr("requests.post", Mock(return_value=response))
    with pytest.raises(RoleWorkflowError, match="API_KEY_INVALID.*Replace GEMINI_API_KEY") as exc:
        call_verifier(GeminiRoleClient("test-key"))
    assert "test-key" not in str(exc.value)


def test_other_gemini_bad_requests_keep_the_generic_diagnostic(monkeypatch):
    response = Mock(status_code=400)
    response.json.side_effect = ValueError("unparseable response")
    monkeypatch.setattr("requests.post", Mock(return_value=response))
    with pytest.raises(RoleWorkflowError, match=r"HTTP 400\)\. Check the project key"):
        call_verifier(GeminiRoleClient("test-key"))


@pytest.mark.parametrize("finish_reason,answer,error", [
    ("STOP", "[]", "non-object JSON"),
    ("STOP", "not JSON", "invalid JSON"),
    ("MAX_TOKENS", '{"analysis": "truncated"}', "before completing"),
])
def test_gemini_rejects_unusable_output(monkeypatch, finish_reason, answer, error):
    monkeypatch.setattr("requests.post", Mock(return_value=gemini_response(answer, finish_reason)))
    with pytest.raises(RoleWorkflowError, match=error):
        call_verifier(GeminiRoleClient("test-key"))
