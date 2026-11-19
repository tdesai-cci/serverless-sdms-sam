import json
import os

import boto3

ses = boto3.client("ses")

FROM_EMAIL = os.environ["SES_FROM_EMAIL"]


def lambda_handler(event, context):
    """Consume student-created events from SQS and send welcome emails via SES.

    Uses ReportBatchItemFailures: if one message fails we only report that
    message's ID as failed, so the rest of the batch is not retried.
    """
    batch_item_failures = []

    for record in event.get("Records", []):
        message_id = record.get("messageId")
        try:
            body = json.loads(record["body"])

            if body.get("eventType") != "STUDENT_CREATED":
                # Unknown event type — acknowledge and move on (don't retry)
                continue

            name = body["name"]
            to_email = body["email"]

            ses.send_email(
                Source=FROM_EMAIL,
                Destination={"ToAddresses": [to_email]},
                Message={
                    "Subject": {
                        "Data": "Welcome to SDMS!",
                        "Charset": "UTF-8",
                    },
                    "Body": {
                        "Text": {
                            "Data": (
                                f"Hi {name},\n\n"
                                "Welcome to the Student and Department Management System! "
                                f"Your student account has been created (ID: {body['studentId']}).\n\n"
                                "Regards,\nSDMS Team"
                            ),
                            "Charset": "UTF-8",
                        }
                    },
                },
            )
            print(f"Welcome email sent to {to_email} ({body['studentId']})")

        except Exception as exc:
            # Report only this message as failed → SQS retries just it later
            print(f"Failed to process message {message_id}: {exc}")
            batch_item_failures.append({"itemIdentifier": message_id})

    return {"batchItemFailures": batch_item_failures}
