import pytest
from blockhost_cli.config.config import Config
from blockhost_cli.core.orchestrator import Orchestrator
from blockhost_cli.core.planner import Planner
from blockhost_cli.core.runtime import RuntimeState
from blockhost_cli.context.manager import ContextManager
from blockhost_cli.tools_manager.registry import create_default_registry
from blockhost_cli.safety.approval import ApprovalManager
from blockhost_cli.hooks.hook_system import HookSystem
from blockhost_cli.tracing.trace import Trace
from blockhost_cli.context.compaction import ChatCompaction
from blockhost_cli.client.response import StreamEvent, StreamEventType, TextDelta, ToolCall


class MockLLMClient:
    def __init__(self, turns):
        self.turns = turns
        self.call_count = 0

    async def chat_completion(self, message, tools=None, stream=True):
        if self.call_count < len(self.turns):
            turn_events = self.turns[self.call_count]
            self.call_count += 1
            for ev in turn_events:
                yield ev


@pytest.mark.anyio
async def test_dynamic_react_loop_multi_turn(tmp_path):
    config = Config()
    config.cwd = tmp_path
    registry = create_default_registry(config)
    ctx = ContextManager(config, memory=None, tools=registry.get_tools())

    # Turn 1: Model calls write_file
    # Turn 2: Model finishes and provides final answer
    mock_turns = [
        [
            StreamEvent(
                type=StreamEventType.TOOL_CALL_COMPLETE,
                tool_call=ToolCall(
                    call_id="call_1",
                    name="write_file",
                    arguments={"path": str(tmp_path / "hello.txt"), "content": "Hello World"},
                ),
            ),
            StreamEvent(type=StreamEventType.MESSAGE_COMPLETE),
        ],
        [
            StreamEvent(
                type=StreamEventType.TEXT_DELTA,
                text_delta=TextDelta(content="I have written hello.txt successfully."),
            ),
            StreamEvent(type=StreamEventType.MESSAGE_COMPLETE),
        ],
    ]

    mock_client = MockLLMClient(mock_turns)

    runtime = RuntimeState(
        config=config,
        client=mock_client,
        context_manager=ctx,
        tool_registry=registry,
        approval_manager=ApprovalManager(config, tmp_path),
        hook_system=HookSystem(config),
        trace_system=Trace(),
        chat_compactor=ChatCompaction(client=mock_client),
        project_graph_context="",
    )

    orchestrator = Orchestrator(runtime=runtime, planner=Planner(mock_client), max_turns=5)

    events = []
    async for event in orchestrator.run("Write hello.txt with content Hello World"):
        events.append(event)

    # Verify file was written
    target_file = tmp_path / "hello.txt"
    assert target_file.exists()
    assert target_file.read_text() == "Hello World"

    # Verify multi-turn progression
    assert mock_client.call_count == 2
    event_types = [e.type.value for e in events]
    assert "agent_start" in event_types
    assert "tool_call_start" in event_types
    assert "tool_call_end" in event_types
    assert "text_delta" in event_types
    assert "text_complete" in event_types
    assert "agent_end" in event_types
