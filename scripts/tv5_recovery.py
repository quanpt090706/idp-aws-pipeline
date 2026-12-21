"""Verify SQS retries and native redrive with one synthetic message in disposable queues."""

import secrets
import sys
import time

from tv5_measure import base, check, json, s


def run():
    check()
    q = s.client("sqs")
    tag = "idp-dev-proof-" + secrets.token_hex(8)
    created = []

    def new(name, **kw):
        u = q.create_queue(
            QueueName=tag + name,
            Attributes={
                "VisibilityTimeout": "3",
                "MessageRetentionPeriod": "3600",
                "SqsManagedSseEnabled": "true",
                **kw,
            },
        )["QueueUrl"]
        assert u.endswith("/" + tag + name)
        created.append(u)
        return u

    def arn(u):
        return q.get_queue_attributes(QueueUrl=u, AttributeNames=["QueueArn"])[
            "Attributes"
        ]["QueueArn"]

    def take(u):
        return q.receive_message(
            QueueUrl=u,
            MaxNumberOfMessages=1,
            WaitTimeSeconds=2,
            MessageSystemAttributeNames=["ApproximateReceiveCount"],
        ).get("Messages", [])

    try:
        dl = new("-dlq")
        dest = arn(dl)
        main = new(
            "-source",
            RedrivePolicy=json.dumps(
                {"deadLetterTargetArn": dest, "maxReceiveCount": 5}
            ),
        )
        q.set_queue_attributes(
            QueueUrl=dl,
            Attributes={
                "RedriveAllowPolicy": json.dumps(
                    {"redrivePermission": "byQueue", "sourceQueueArns": [arn(main)]}
                )
            },
        )
        time.sleep(8)
        start = time.time()
        q.send_message(QueueUrl=main, MessageBody=tag)
        counts = []
        while time.time() - start < 75:
            got = take(main)
            if got:
                assert got[0]["Body"] == tag
                counts.append(int(got[0]["Attributes"]["ApproximateReceiveCount"]))
                print("temporary failure", counts[-1], flush=True)
                time.sleep(3.2)
            elif len(counts) >= 5:
                break
        assert counts == [1, 2, 3, 4, 5]
        for _ in range(8):
            got = take(dl)
            if got:
                break
        assert got and got[0]["Body"] == tag
        moved = time.time()
        q.change_message_visibility(
            QueueUrl=dl, ReceiptHandle=got[0]["ReceiptHandle"], VisibilityTimeout=0
        )
        time.sleep(4)
        q.start_message_move_task(
            SourceArn=dest, DestinationArn=arn(main), MaxNumberOfMessagesPerSecond=1
        )
        for _ in range(40):
            jobs = q.list_message_move_tasks(SourceArn=dest)["Results"]
            if jobs and jobs[0]["Status"] in ("COMPLETED", "FAILED"):
                break
            time.sleep(2)
        assert jobs[0]["Status"] == "COMPLETED"
        for _ in range(6):
            got = take(main)
            if got:
                break
        assert got and got[0]["Body"] == tag
        q.delete_message(QueueUrl=main, ReceiptHandle=got[0]["ReceiptHandle"])
        end = time.time()
        assert not take(main) and not take(dl)
        data = dict(
            attempts=counts,
            to_dlq_s=round(moved - start, 2),
            recovery_s=round(end - moved, 2),
            body_matches=True,
            task=jobs[0]["Status"],
            empty_polls=True,
        )
        print(data)
        (base / "recovery.json").write_text(json.dumps(data))
    finally:
        for u in reversed(created):
            q.delete_queue(QueueUrl=u)
        print("Temporary queues removed", len(created))


if __name__ == "__main__":
    if sys.argv[1:] != ["--confirm-isolated-test"] or not __debug__:
        sys.exit("Needs --confirm-isolated-test")
    run()
