"""ASL: Notification nhận execution_id để giữ chỗ trước khi gửi SES và retry khi SES throttling."""
import json
from pathlib import Path

ASL = json.loads((Path(__file__).parents[2] / "infra/step_functions/state_machine.asl.json").read_text(encoding="utf-8"))
NOTIFY = ("SendCompletionNotification", "SendFailureNotification")


def test_notification_payload_carries_execution_id():
    for name in NOTIFY:
        assert ASL["States"][name]["Parameters"]["Payload"]["execution_id.$"] == "$$.Execution.Id"


def test_notification_retries_only_explicit_ses_rejection_before_catch():
    for name in NOTIFY:
        state = ASL["States"][name]
        retry = [r for r in state["Retry"] if r["ErrorEquals"] == ["NotificationRetryableError"]]
        assert len(retry) == 1 and retry[0]["MaxAttempts"] == 3
        # Catch nuốt mọi lỗi còn lại để email không làm đổi trạng thái tài liệu.
        assert state["Catch"][0]["ErrorEquals"] == ["States.ALL"]
