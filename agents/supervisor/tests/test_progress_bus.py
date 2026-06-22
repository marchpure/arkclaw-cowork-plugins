from __future__ import annotations

import asyncio
import json
import unittest

from test_support import install_test_stubs

install_test_stubs()

from progress_bus import EVENT_TYPE_READY, ProgressBus, ProgressEvent  # noqa: E402
from sse_stream import encode_sse_frame, stream_events  # noqa: E402


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class ProgressBusTests(unittest.TestCase):
    def test_publish_only_reaches_matching_subscriber(self):
        async def scenario():
            bus = ProgressBus()
            sub = await bus.subscribe(account_id="acct-a", task_id="task-1")
            # ready event already enqueued
            ready = await sub.get(timeout=1.0)
            self.assertEqual(EVENT_TYPE_READY, ready.event_type)

            # other account / other task should not reach sub
            await bus.publish(
                ProgressEvent(
                    event_type="step.transition",
                    account_id="acct-b",
                    task_id="task-1",
                    step_id="s1",
                    status="running",
                )
            )
            await bus.publish(
                ProgressEvent(
                    event_type="step.transition",
                    account_id="acct-a",
                    task_id="task-other",
                    step_id="s1",
                    status="running",
                )
            )
            # matching one reaches it
            await bus.publish(
                ProgressEvent(
                    event_type="step.transition",
                    account_id="acct-a",
                    task_id="task-1",
                    step_id="s1",
                    status="running",
                )
            )
            evt = await sub.get(timeout=1.0)
            self.assertEqual("step.transition", evt.event_type)
            self.assertEqual("acct-a", evt.account_id)
            self.assertEqual("task-1", evt.task_id)
            await sub.aclose()

        _run(scenario())

    def test_subscribe_requires_account_and_task(self):
        async def scenario():
            bus = ProgressBus()
            with self.assertRaises(ValueError):
                await bus.subscribe(account_id="", task_id="t")
            with self.assertRaises(ValueError):
                await bus.subscribe(account_id="a", task_id="")

        _run(scenario())

    def test_full_queue_drops_event_for_slow_subscriber(self):
        async def scenario():
            bus = ProgressBus(queue_capacity=2)
            sub = await bus.subscribe(account_id="acct", task_id="task-1")
            # First slot consumed by ready event; second by this one
            await bus.publish(
                ProgressEvent(
                    event_type="step.transition",
                    account_id="acct",
                    task_id="task-1",
                )
            )
            # Third publish should be silently dropped for this slow sub
            delivered = await bus.publish(
                ProgressEvent(
                    event_type="step.transition",
                    account_id="acct",
                    task_id="task-1",
                )
            )
            self.assertEqual(0, delivered)
            await sub.aclose()

        _run(scenario())

    def test_close_unregisters_subscriber(self):
        async def scenario():
            bus = ProgressBus()
            sub = await bus.subscribe(account_id="acct", task_id="task-1")
            self.assertEqual(1, bus.active_subscriber_count())
            await sub.aclose()
            self.assertEqual(0, bus.active_subscriber_count())

        _run(scenario())


class SseFrameTests(unittest.TestCase):
    def test_encode_sse_frame_structure(self):
        event = ProgressEvent(
            event_type="step.transition",
            account_id="acct",
            task_id="task-1",
            step_id="s1",
            status="running",
            capability_type="mcp",
            capability_name="demo.echo",
        )
        frame = encode_sse_frame(event)
        self.assertTrue(frame.startswith("event: step.transition\n"))
        self.assertIn("\ndata: ", frame)
        self.assertTrue(frame.endswith("\n\n"))
        # payload is valid JSON
        json_payload = frame.split("data: ", 1)[1].rstrip("\n")
        decoded = json.loads(json_payload)
        self.assertEqual("acct", decoded["account_id"])
        self.assertEqual("running", decoded["status"])

    def test_stream_events_emits_keepalive_then_real_event(self):
        async def scenario():
            bus = ProgressBus()

            async def emit_after():
                await asyncio.sleep(0.05)
                await bus.publish(
                    ProgressEvent(
                        event_type="step.transition",
                        account_id="acct",
                        task_id="task-1",
                        status="running",
                    )
                )
                await bus.publish(
                    ProgressEvent(
                        event_type="task.completed",
                        account_id="acct",
                        task_id="task-1",
                        status="completed",
                    )
                )

            asyncio.create_task(emit_after())
            frames: list[str] = []
            async for frame in stream_events(
                bus=bus,
                account_id="acct",
                task_id="task-1",
                heartbeat_seconds=10.0,
            ):
                frames.append(frame)
            # ready + transition + task.completed
            self.assertEqual(3, len(frames))
            self.assertIn("stream.ready", frames[0])
            self.assertIn("step.transition", frames[1])
            self.assertIn("task.completed", frames[2])

        _run(scenario())

    def test_stream_emits_keepalive_on_idle(self):
        async def scenario():
            bus = ProgressBus()

            async def terminate():
                # Idle for ~0.05s so the keepalive fires once, then close out.
                await asyncio.sleep(0.06)
                await bus.publish(
                    ProgressEvent(
                        event_type="task.completed",
                        account_id="acct",
                        task_id="task-1",
                        status="completed",
                    )
                )

            asyncio.create_task(terminate())
            frames: list[str] = []
            async for frame in stream_events(
                bus=bus,
                account_id="acct",
                task_id="task-1",
                heartbeat_seconds=0.02,
            ):
                frames.append(frame)
            # We should have at least one ": keepalive" frame between ready
            # and task.completed.
            keepalives = [f for f in frames if f.startswith(": keepalive")]
            self.assertGreaterEqual(len(keepalives), 1)

        _run(scenario())


if __name__ == "__main__":
    unittest.main()
