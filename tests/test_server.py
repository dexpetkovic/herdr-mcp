import logging
import sqlite3
from contextlib import closing

import pytest
from conftest import (
    EARLIER_AND_NEW_ANSWER,
    EXCHANGE_ID,
    FRAMED_BUSY_MESSAGE,
    FRAMED_LONGEST_MESSAGE,
    FRAMED_MESSAGE,
    FRAMED_QUOTED_MESSAGE,
    INITIALIZE_REQUEST,
    LIST_AGENTS_CALL,
    LONGEST_MESSAGE,
    MESSAGE,
    ORCHESTRATOR_SUMMARY,
    PANE_ID_REFUSAL,
    PROMPT_FAILURE_SENTENCES,
    QUOTED_MESSAGE,
    RECAP,
    SCREEN_TEXT,
    SEND_MESSAGE_REFUSALS,
    SNAPSHOT_ARGS,
    TRIMMED_EARLIER_AND_NEW_ANSWER,
    TRIMMED_SCREEN,
    failed_with,
    mcp_session,
    orchestrator_snapshot,
    prompt_args,
    screen_read_args,
    settled_as,
    succeeded,
    tool_call,
)

from herdr_mcp.herdr.client import Herdr, RunResult
from herdr_mcp.server import (
    SERVER_INSTRUCTIONS,
    AgentSummary,
    summarise_agents,
    trim_screen_text,
)


def test_list_agents_over_streamable_http_returns_only_the_orchestrator(snapshot_json, fake_runner):
    snapshot = orchestrator_snapshot(snapshot_json)
    herdr = Herdr("herdr", fake_runner({SNAPSHOT_ARGS: succeeded(snapshot)}))

    with mcp_session(herdr) as (client, headers):
        response = client.post("/mcp", headers=headers, json=LIST_AGENTS_CALL)

    assert response.headers["content-type"] == "application/json"
    assert response.json()["result"]["structuredContent"] == {"agents": [ORCHESTRATOR_SUMMARY]}


def test_unlisted_host_is_rejected(snapshot_herdr):
    with mcp_session(snapshot_herdr) as (client, headers):
        response = client.post(
            "/mcp", headers={**headers, "Host": "evil.example"}, json=LIST_AGENTS_CALL
        )

    assert response.status_code == 421


def test_herdr_not_running_is_spoken_as_one_sentence(fake_runner):
    herdr = Herdr("herdr", fake_runner({SNAPSHOT_ARGS: failed_with("server_not_running")}))

    with mcp_session(herdr) as (client, headers):
        result = client.post("/mcp", headers=headers, json=LIST_AGENTS_CALL).json()["result"]

    assert (result["isError"], result["content"]) == (
        True,
        [{"type": "text", "text": "herdr is not running on the server."}],
    )


def test_summarise_agents_leaves_out_agents_outside_the_orchestrator_position(snapshot_herdr):
    assert summarise_agents(snapshot_herdr.snapshot()) == []


def test_unnamed_orchestrator_is_listed_by_its_pane_id(snapshot_json, fake_runner):
    snapshot = orchestrator_snapshot(snapshot_json, name=None)
    herdr = Herdr("herdr", fake_runner({SNAPSHOT_ARGS: succeeded(snapshot)}))

    assert summarise_agents(herdr.snapshot()) == [
        AgentSummary(**{**ORCHESTRATOR_SUMMARY, "target": "w1:p1"})
    ]


@pytest.mark.parametrize("name", ["rev-main", "hm-rev-main"])
def test_reviewer_alone_in_tab_one_is_not_listed(snapshot_json, fake_runner, name):
    snapshot = orchestrator_snapshot(snapshot_json, name=name)
    herdr = Herdr("herdr", fake_runner({SNAPSHOT_ARGS: succeeded(snapshot)}))

    assert summarise_agents(herdr.snapshot()) == []


def test_summary_without_kind_says_unknown(snapshot_json, fake_runner):
    snapshot = orchestrator_snapshot(snapshot_json)
    snapshot["result"]["snapshot"]["agents"][0]["agent"] = None
    herdr = Herdr("herdr", fake_runner({SNAPSHOT_ARGS: succeeded(snapshot)}))

    assert summarise_agents(herdr.snapshot())[0].kind == "unknown"


def test_initialize_returns_server_instructions(snapshot_herdr):
    with mcp_session(snapshot_herdr) as (client, headers):
        del headers["Mcp-Session-Id"]
        result = client.post("/mcp", headers=headers, json=INITIALIZE_REQUEST).json()["result"]

    assert result["instructions"] == SERVER_INSTRUCTIONS


def test_list_agents_logs_one_tool_call(snapshot_herdr, caplog):
    caplog.set_level(logging.INFO, logger="herdr_mcp")
    with mcp_session(snapshot_herdr) as (client, headers):
        client.post("/mcp", headers=headers, json=LIST_AGENTS_CALL)

    records = [record for record in caplog.records if record.getMessage() == "tool call"]
    assert [(record.tool, record.outcome) for record in records] == [("list_agents", "ok")]
    assert isinstance(records[0].duration_ms, int)
    assert records[0].duration_ms >= 0


def test_failing_list_agents_logs_an_error_outcome(failing_herdr, caplog):
    caplog.set_level(logging.INFO, logger="herdr_mcp")
    with mcp_session(failing_herdr) as (client, headers):
        client.post("/mcp", headers=headers, json=LIST_AGENTS_CALL)

    records = [record for record in caplog.records if record.getMessage() == "tool call"]
    assert [(record.tool, record.outcome) for record in records] == [("list_agents", "error")]


def test_trim_screen_text_drops_trailing_spaces_and_repeated_blank_lines():
    assert trim_screen_text(SCREEN_TEXT) == TRIMMED_SCREEN


def test_trim_screen_text_keeps_the_last_4000_characters():
    assert trim_screen_text("x" * 3000 + "\n" + "y" * 3000) == "x" * 999 + "\n" + "y" * 3000


def test_trim_screen_text_names_an_empty_screen():
    assert trim_screen_text("\n  \n") == "The screen is empty."


@pytest.mark.parametrize("target", ["alpha", "w1:p2"])
def test_get_agent_activity_returns_the_trimmed_screen(fake_runner, caplog, target):
    caplog.set_level(logging.INFO, logger="herdr_mcp")
    herdr = Herdr("herdr", fake_runner({screen_read_args(target): RunResult(0, SCREEN_TEXT, "")}))

    with mcp_session(herdr) as (client, headers):
        call = tool_call("get_agent_activity", {"agent": target})
        result = client.post("/mcp", headers=headers, json=call).json()["result"]

    assert result["structuredContent"] == {"target": target, "screen": TRIMMED_SCREEN}
    records = [record for record in caplog.records if record.getMessage() == "tool call"]
    assert [(record.tool, record.outcome) for record in records] == [("get_agent_activity", "ok")]


def test_get_agent_activity_for_a_missing_agent_says_none_matches(fake_runner, caplog):
    caplog.set_level(logging.INFO, logger="herdr_mcp")
    herdr = Herdr("herdr", fake_runner({screen_read_args("delta"): failed_with("agent_not_found")}))

    with mcp_session(herdr) as (client, headers):
        call = tool_call("get_agent_activity", {"agent": "delta"})
        result = client.post("/mcp", headers=headers, json=call).json()["result"]

    assert (result["isError"], result["content"]) == (
        True,
        [{"type": "text", "text": "No running agent matches that target."}],
    )
    records = [record for record in caplog.records if record.getMessage() == "tool call"]
    assert [(record.tool, record.outcome) for record in records] == [
        ("get_agent_activity", "error")
    ]


def test_get_agent_activity_rejects_an_option_shaped_target(fake_runner):
    with mcp_session(Herdr("herdr", fake_runner({}))) as (client, headers):
        call = tool_call("get_agent_activity", {"agent": "-x"})
        result = client.post("/mcp", headers=headers, json=call).json()["result"]

    assert (result["isError"], result["content"]) == (
        True,
        [{"type": "text", "text": "That is not an agent name or pane id."}],
    )


@pytest.mark.parametrize(
    ("agent", "text", "snapshot_changes", "expected_calls", "sentence"), SEND_MESSAGE_REFUSALS
)
def test_send_message_refuses_without_prompting(
    snapshot_json, fake_runner, caplog, agent, text, snapshot_changes, expected_calls, sentence
):
    caplog.set_level(logging.INFO, logger="herdr_mcp")
    snapshot = orchestrator_snapshot(snapshot_json, **snapshot_changes)
    runner = fake_runner({SNAPSHOT_ARGS: succeeded(snapshot)})

    with mcp_session(Herdr("herdr", runner)) as (client, headers):
        call = tool_call("send_message", {"agent": agent, "text": text})
        result = client.post("/mcp", headers=headers, json=call).json()["result"]

    assert (result["isError"], result["content"]) == (True, [{"type": "text", "text": sentence}])
    assert runner.calls == expected_calls
    records = [record for record in caplog.records if record.getMessage() == "tool call"]
    assert [(record.tool, record.outcome) for record in records] == [("send_message", "error")]


def test_send_message_to_a_pane_id_keeps_the_pane_refusal_when_the_snapshot_fails(
    fake_runner, caplog
):
    caplog.set_level(logging.INFO, logger="herdr_mcp")
    runner = fake_runner({SNAPSHOT_ARGS: failed_with("server_not_running")})

    with mcp_session(Herdr("herdr", runner)) as (client, headers):
        call = tool_call("send_message", {"agent": "w1:p1", "text": MESSAGE})
        result = client.post("/mcp", headers=headers, json=call).json()["result"]

    assert (result["isError"], result["content"]) == (
        True,
        [{"type": "text", "text": PANE_ID_REFUSAL}],
    )
    herdr_error_records = [
        record for record in caplog.records if record.getMessage() == "herdr call failed"
    ]
    assert [record.herdr_code for record in herdr_error_records] == ["server_not_running"]


@pytest.mark.parametrize(("prompt_result", "sentence"), PROMPT_FAILURE_SENTENCES)
def test_send_message_speaks_each_prompt_failure(
    snapshot_json, fake_runner, prompt_result, sentence
):
    runner = fake_runner(
        {
            SNAPSHOT_ARGS: succeeded(orchestrator_snapshot(snapshot_json)),
            prompt_args("alpha", FRAMED_MESSAGE): prompt_result,
        }
    )

    with mcp_session(Herdr("herdr", runner)) as (client, headers):
        call = tool_call("send_message", {"agent": "alpha", "text": MESSAGE})
        result = client.post("/mcp", headers=headers, json=call).json()["result"]

    assert (result["isError"], result["content"]) == (True, [{"type": "text", "text": sentence}])


@pytest.mark.parametrize(
    ("status", "text", "framed_text"),
    [
        ("idle", MESSAGE, FRAMED_MESSAGE),
        ("done", QUOTED_MESSAGE, FRAMED_QUOTED_MESSAGE),
        ("idle", LONGEST_MESSAGE, FRAMED_LONGEST_MESSAGE),
    ],
)
def test_send_message_frames_the_words_and_returns_the_screen_after_the_turn_settles(
    snapshot_json, fake_runner, caplog, status, text, framed_text
):
    caplog.set_level(logging.INFO, logger="herdr_mcp")
    runner = fake_runner(
        {
            SNAPSHOT_ARGS: succeeded(orchestrator_snapshot(snapshot_json, status=status)),
            prompt_args("alpha", framed_text): settled_as("done"),
            screen_read_args("alpha"): RunResult(0, EARLIER_AND_NEW_ANSWER, ""),
        }
    )

    with mcp_session(Herdr("herdr", runner)) as (client, headers):
        call = tool_call("send_message", {"agent": "alpha", "text": text})
        result = client.post("/mcp", headers=headers, json=call).json()["result"]

    assert result["structuredContent"] == {
        "target": "alpha",
        "sent": True,
        "sent_while_busy": False,
        "screen": TRIMMED_EARLIER_AND_NEW_ANSWER,
        "waiting_on_dialog": False,
    }
    assert runner.calls == [
        SNAPSHOT_ARGS,
        prompt_args("alpha", framed_text),
        screen_read_args("alpha"),
    ]
    records = [record for record in caplog.records if record.getMessage() == "tool call"]
    assert [(record.tool, record.outcome) for record in records] == [("send_message", "ok")]


def test_send_message_that_settles_on_a_dialog_survives_a_failed_screen_read(
    snapshot_json, fake_runner
):
    runner = fake_runner(
        {
            SNAPSHOT_ARGS: succeeded(orchestrator_snapshot(snapshot_json)),
            prompt_args("alpha", FRAMED_MESSAGE): settled_as("blocked"),
            screen_read_args("alpha"): failed_with("agent_not_found"),
        }
    )

    with mcp_session(Herdr("herdr", runner)) as (client, headers):
        call = tool_call("send_message", {"agent": "alpha", "text": MESSAGE})
        result = client.post("/mcp", headers=headers, json=call).json()["result"]

    assert result["structuredContent"] == {
        "target": "alpha",
        "sent": True,
        "sent_while_busy": False,
        "screen": None,
        "waiting_on_dialog": True,
    }


def test_send_message_to_a_busy_claude_orchestrator_sends_without_waiting(
    snapshot_json, fake_runner
):
    runner = fake_runner(
        {
            SNAPSHOT_ARGS: succeeded(orchestrator_snapshot(snapshot_json, status="working")),
            prompt_args("alpha", FRAMED_BUSY_MESSAGE, wait=False): settled_as("working"),
            screen_read_args("alpha"): RunResult(0, SCREEN_TEXT, ""),
        }
    )

    with mcp_session(Herdr("herdr", runner)) as (client, headers):
        call = tool_call("send_message", {"agent": "alpha", "text": MESSAGE})
        result = client.post("/mcp", headers=headers, json=call).json()["result"]

    assert runner.calls == [
        SNAPSHOT_ARGS,
        prompt_args("alpha", FRAMED_BUSY_MESSAGE, wait=False),
        screen_read_args("alpha"),
    ]
    assert result["structuredContent"] == {
        "target": "alpha",
        "sent": True,
        "sent_while_busy": True,
        "screen": TRIMMED_SCREEN,
        "waiting_on_dialog": False,
    }


def test_send_message_rejects_a_text_over_2000_characters(fake_runner):
    runner = fake_runner({})

    with mcp_session(Herdr("herdr", runner)) as (client, headers):
        call = tool_call("send_message", {"agent": "alpha", "text": "x" * 2001})
        result = client.post("/mcp", headers=headers, json=call).json()["result"]

    assert result["isError"] is True
    assert runner.calls == []


def test_delivered_message_and_its_recap_appear_in_the_recent_conversation(
    snapshot_json, fake_runner, history
):
    runner = fake_runner(
        {
            SNAPSHOT_ARGS: succeeded(orchestrator_snapshot(snapshot_json)),
            prompt_args("alpha", FRAMED_MESSAGE): settled_as("done"),
            screen_read_args("alpha"): RunResult(0, SCREEN_TEXT, ""),
        }
    )

    with mcp_session(Herdr("herdr", runner), history) as (client, headers):
        send = tool_call("send_message", {"agent": "alpha", "text": MESSAGE})
        client.post("/mcp", headers=headers, json=send)
        recap = tool_call("save_reply_recap", {"exchange_id": EXCHANGE_ID, "recap": RECAP})
        saved = client.post("/mcp", headers=headers, json=recap).json()["result"]
        read = tool_call("get_recent_conversation", {})
        result = client.post("/mcp", headers=headers, json=read).json()["result"]

    assert saved["structuredContent"] == {"exchange_id": EXCHANGE_ID}
    assert result["structuredContent"] == {
        "exchanges": [
            {
                "exchange_id": EXCHANGE_ID,
                "sent_at": "2026-11-27T08:00:00+00:00",
                "orchestrator": "alpha",
                "message": MESSAGE,
                "recap": RECAP,
            }
        ]
    }


def test_refused_prompt_leaves_the_history_empty(snapshot_json, fake_runner, history):
    runner = fake_runner(
        {
            SNAPSHOT_ARGS: succeeded(orchestrator_snapshot(snapshot_json)),
            prompt_args("alpha", FRAMED_MESSAGE): failed_with("agent_blocked"),
        }
    )

    with mcp_session(Herdr("herdr", runner), history) as (client, headers):
        client.post(
            "/mcp",
            headers=headers,
            json=tool_call("send_message", {"agent": "alpha", "text": MESSAGE}),
        )

    assert history.recent_exchanges() == []


def test_busy_send_is_stored_and_gains_its_recap_later(snapshot_json, fake_runner, history):
    runner = fake_runner(
        {
            SNAPSHOT_ARGS: succeeded(orchestrator_snapshot(snapshot_json, status="working")),
            prompt_args("alpha", FRAMED_BUSY_MESSAGE, wait=False): settled_as("working"),
            screen_read_args("alpha"): RunResult(0, SCREEN_TEXT, ""),
        }
    )

    with mcp_session(Herdr("herdr", runner), history) as (client, headers):
        client.post(
            "/mcp",
            headers=headers,
            json=tool_call("send_message", {"agent": "alpha", "text": MESSAGE}),
        )
        recaps_before = [exchange.recap for exchange in history.recent_exchanges()]
        recap = tool_call("save_reply_recap", {"exchange_id": EXCHANGE_ID, "recap": RECAP})
        client.post("/mcp", headers=headers, json=recap)

    recaps_after = [exchange.recap for exchange in history.recent_exchanges()]
    assert (recaps_before, recaps_after) == ([None], [RECAP])


def test_send_to_a_locked_history_returns_the_normal_result_and_logs_a_warning(
    snapshot_json, fake_runner, history, history_path, caplog
):
    caplog.set_level(logging.INFO, logger="herdr_mcp")
    runner = fake_runner(
        {
            SNAPSHOT_ARGS: succeeded(orchestrator_snapshot(snapshot_json)),
            prompt_args("alpha", FRAMED_MESSAGE): settled_as("done"),
            screen_read_args("alpha"): RunResult(0, SCREEN_TEXT, ""),
        }
    )

    with (
        closing(sqlite3.connect(history_path, isolation_level=None)) as other_writer,
        mcp_session(Herdr("herdr", runner), history) as (client, headers),
    ):
        other_writer.execute("BEGIN IMMEDIATE")
        call = tool_call("send_message", {"agent": "alpha", "text": MESSAGE})
        result = client.post("/mcp", headers=headers, json=call).json()["result"]

    assert result["structuredContent"] == {
        "target": "alpha",
        "sent": True,
        "sent_while_busy": False,
        "screen": TRIMMED_SCREEN,
        "waiting_on_dialog": False,
    }
    warnings = [
        record for record in caplog.records if record.getMessage() == "history write failed"
    ]
    assert len(warnings) == 1


def test_save_reply_recap_rejects_a_malformed_exchange_id(fake_runner):
    with mcp_session(Herdr("herdr", fake_runner({}))) as (client, headers):
        call = tool_call("save_reply_recap", {"exchange_id": "XYZ", "recap": RECAP})
        result = client.post("/mcp", headers=headers, json=call).json()["result"]

    assert (result["isError"], result["content"]) == (
        True,
        [{"type": "text", "text": "That is not an exchange id from a voice message."}],
    )
