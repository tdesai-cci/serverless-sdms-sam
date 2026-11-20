import json
import logging
import os

import boto3

from sdms_config import get_param

# SES client (runs once per cold start)
ses = boto3.client("ses")
logger = logging.getLogger()

# Runtime config lives in SSM Parameter Store under this prefix:
#   /sdms/<stage>/email/from-address      - verified SES sender
#   /sdms/<stage>/email/welcome-subject   - subject, supports {name}
#   /sdms/<stage>/email/welcome-template  - body, supports {name},
#                                           {studentId}, {departmentId}
#   /sdms/<stage>/config/log-level        - shared log verbosity
# Editing any of these takes effect within ~60s, with no redeploy.
PARAM_PREFIX = os.environ["SDMS_PARAM_PREFIX"]


def lambda_handler(event, context):
    """Consume student-created events from SQS and send welcome emails via SES.

    Uses ReportBatchItemFailures: if one message fails we only report that
    message's ID as failed, so the rest of the batch is not retried.
    """
    logger.setLevel(get_param(f"{PARAM_PREFIX}/config/log-level"))

    batch_item_failures = []

    for record in event.get("Records", []):
        message_id = record.get("messageId")
        try:
            body = json.loads(record["body"])

            if body.get("eventType") != "STUDENT_CREATED":
                # Unknown event type - acknowledge and move on (don't retry)
                continue

            name = body["name"]
            to_email = body["email"]

            # Config from Parameter Store: sender, subject and body can all
            # be changed at runtime without redeploying
            source = get_param(f"{PARAM_PREFIX}/email/from-address")
            subject = get_param(
                f"{PARAM_PREFIX}/email/welcome-subject"
            ).format(name=name)
            template = get_param(f"{PARAM_PREFIX}/email/welcome-template")
            text = template.format(
                name=name,
                studentId=body["studentId"],
                departmentId=body["departmentId"],
            )

            ses.send_email(
                Source=source,
                Destination={"ToAddresses": [to_email]},
                Message={
                    "Subject": {
                        "Data": subject,
                        "Charset": "UTF-8",
                    },
                    "Body": {
                        "Text": {
                            "Data": text,
                            "Charset": "UTF-8",
                        }
                    },
                },
            )
            logger.info(
                "Welcome email sent to %s (%s)", to_email, body["studentId"]
            )

        except Exception:
            # Report only this message as failed -> SQS retries just it later
            logger.exception("Failed to process message %s", message_id)
            batch_item_failures.append({"itemIdentifier": message_id})

    return {"batchItemFailures": batch_item_failures}
