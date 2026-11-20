import json
import logging
import os
import re
import uuid

import boto3
from boto3.dynamodb.conditions import Attr
from botocore.exceptions import ClientError

from sdms_config import get_param


# Connect to DynamoDB (runs once per cold start).
# DYNAMODB_ENDPOINT is only set for local testing with DynamoDB Local;
# in AWS it is empty, so boto3 uses the real service.
dynamodb = boto3.resource(
    "dynamodb",
    endpoint_url=os.environ.get("DYNAMODB_ENDPOINT") or None
)

students_table = dynamodb.Table(os.environ["STUDENTS_TABLE"])
departments_table = dynamodb.Table(os.environ["DEPARTMENTS_TABLE"])

# SQS client for async events (runs once per cold start)
sqs = boto3.client("sqs")

# Runtime config lives in SSM Parameter Store under this prefix
# (e.g. /sdms/dev/config/log-level) - read via sdms_config.get_param
PARAM_PREFIX = os.environ["SDMS_PARAM_PREFIX"]

logger = logging.getLogger()
logger.setLevel(logging.INFO)  # default until the SSM value is read


# Common response function
def response(status_code, data):
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*"
        },
        # default=str protects against DynamoDB Decimal values
        "body": json.dumps(data, default=str)
    }


# Email validation
def is_valid_email(email):
    pattern = r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$"
    return re.match(pattern, email) is not None


# Parse incoming JSON body (must be a JSON object)
def get_body(event):
    body = json.loads(event.get("body") or "{}")

    if not isinstance(body, dict):
        raise json.JSONDecodeError("Body must be a JSON object", "", 0)

    return body


# Check whether a department exists
def department_exists(department_id):
    result = departments_table.get_item(
        Key={"departmentId": department_id}
    )

    return "Item" in result


# 1. Create a student
def create_student(body):

    required_fields = ["name", "email", "departmentId"]

    for field in required_fields:
        if not isinstance(body.get(field), str) or not body[field].strip():
            return response(400, {
                "error": f"{field} is required and must be a non-empty string"
            })

    department_id = body["departmentId"].strip()

    # Validate email format
    email = body["email"].strip()

    if not is_valid_email(email):
        return response(400, {
            "error": "Invalid email address"
        })

    # Verify department exists
    if not department_exists(department_id):
        return response(400, {
            "error": "Department does not exist",
            "departmentId": department_id
        })

    student = {
        "studentId": str(uuid.uuid4()),
        "name": body["name"].strip(),
        "email": email,
        "departmentId": department_id
    }

    students_table.put_item(Item=student)

    # Fire-and-forget: enqueue a "student created" event for the email worker.
    # If SQS fails we still return 201 — the write succeeded; the email is best-effort.
    try:
        sqs.send_message(
            QueueUrl=os.environ["STUDENT_EVENTS_QUEUE_URL"],
            MessageBody=json.dumps({
                "eventType": "STUDENT_CREATED",
                "studentId": student["studentId"],
                "name": student["name"],
                "email": student["email"],
                "departmentId": student["departmentId"],
            })
        )
    except Exception:
        logger.exception("Failed to enqueue welcome email for %s", email)

    return response(201, {
        "message": "Student created successfully",
        "student": student
    })


# 2. Get students (optionally search by name, case-insensitive, match anywhere)
def get_students(name=None):

    result = students_table.scan()
    students = result.get("Items", [])

    # Handle pagination
    while "LastEvaluatedKey" in result:
        result = students_table.scan(
            ExclusiveStartKey=result["LastEvaluatedKey"]
        )
        students.extend(result.get("Items", []))

    if name:
        search = name.lower()
        students = [
            s for s in students
            if search in s.get("name", "").lower()
        ]

    return response(200, {
        "students": students,
        "count": len(students)
    })


# 3. Get one student
def get_student(student_id):

    result = students_table.get_item(
        Key={"studentId": student_id}
    )

    student = result.get("Item")

    if not student:
        return response(404, {
            "error": "Student not found"
        })

    return response(200, {
        "student": student
    })


# 4. Update a student (partial update)
def update_student(student_id, body):

    allowed_fields = ["name", "email", "departmentId"]

    # Keep only allowed fields
    updates = {
        key: value
        for key, value in body.items()
        if key in allowed_fields
    }

    if not updates:
        return response(400, {
            "error": "Provide at least one valid field to update"
        })

    # Validate fields
    for field, value in updates.items():

        if not isinstance(value, str) or not value.strip():
            return response(400, {
                "error": f"{field} must be a non-empty string"
            })

        updates[field] = value.strip()

    # Validate email if it is being updated
    if "email" in updates:
        if not is_valid_email(updates["email"]):
            return response(400, {
                "error": "Invalid email address"
            })

    # Verify department exists if departmentId is being updated
    if "departmentId" in updates:
        if not department_exists(updates["departmentId"]):
            return response(400, {
                "error": "Department does not exist",
                "departmentId": updates["departmentId"]
            })

    # Build DynamoDB update expression
    expression_parts = []
    expression_names = {}
    expression_values = {}

    for index, (field, value) in enumerate(updates.items()):

        name_placeholder = f"#field{index}"
        value_placeholder = f":value{index}"

        expression_parts.append(
            f"{name_placeholder} = {value_placeholder}"
        )

        expression_names[name_placeholder] = field
        expression_values[value_placeholder] = value

    # Update student in DynamoDB
    try:
        result = students_table.update_item(
            Key={"studentId": student_id},
            UpdateExpression="SET " + ", ".join(expression_parts),
            ExpressionAttributeNames=expression_names,
            ExpressionAttributeValues=expression_values,
            ConditionExpression="attribute_exists(studentId)",
            ReturnValues="ALL_NEW"
        )
    except ClientError as error:
        # Student does not exist -> 404 instead of a generic 500
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return response(404, {
                "error": "Student not found"
            })
        raise

    return response(200, {
        "message": "Student updated successfully",
        "student": result["Attributes"]
    })


# 5. Delete a student
def delete_student(student_id):

    result = students_table.delete_item(
        Key={"studentId": student_id},
        ReturnValues="ALL_OLD"
    )

    deleted_student = result.get("Attributes")

    if not deleted_student:
        return response(404, {
            "error": "Student not found"
        })

    return response(200, {
        "message": "Student deleted successfully",
        "student": deleted_student
    })


# 6. Create a department
def create_department(body):

    department_name = body.get("departmentName")

    if not isinstance(department_name, str) or not department_name.strip():
        return response(400, {
            "error": "departmentName is required"
        })

    department = {
        "departmentId": str(uuid.uuid4()),
        "departmentName": department_name.strip()
    }

    description = body.get("description")

    if description is not None:
        if not isinstance(description, str):
            return response(400, {
                "error": "description must be a string"
            })

        if description.strip():
            department["description"] = description.strip()

    departments_table.put_item(Item=department)

    return response(201, {
        "message": "Department created successfully",
        "department": department
    })


# 7. Get all departments
def get_departments():

    result = departments_table.scan()

    departments = result.get("Items", [])

    # Handle pagination
    while "LastEvaluatedKey" in result:
        result = departments_table.scan(
            ExclusiveStartKey=result["LastEvaluatedKey"]
        )
        departments.extend(result.get("Items", []))

    return response(200, {
        "departments": departments
    })


# 8. Delete a department
def delete_department(department_id):

    # Prevent deleting a department that still has students
    result = students_table.scan(
        FilterExpression=Attr("departmentId").eq(department_id),
        ProjectionExpression="studentId"
    )

    while True:
        if result.get("Items"):
            return response(409, {
                "error": "Cannot delete department because students are assigned to it"
            })

        if "LastEvaluatedKey" not in result:
            break

        result = students_table.scan(
            FilterExpression=Attr("departmentId").eq(department_id),
            ProjectionExpression="studentId",
            ExclusiveStartKey=result["LastEvaluatedKey"]
        )

    result = departments_table.delete_item(
        Key={"departmentId": department_id},
        ReturnValues="ALL_OLD"
    )

    deleted_department = result.get("Attributes")

    if not deleted_department:
        return response(404, {
            "error": "Department not found"
        })

    return response(200, {
        "message": "Department deleted successfully",
        "department": deleted_department
    })


# Main Lambda handler
def lambda_handler(event, context):

    method = event.get("httpMethod")
    resource = event.get("resource")
    path_parameters = event.get("pathParameters") or {}

    try:
        # Log level comes from SSM Parameter Store (cached ~60s), so
        # verbosity can be tuned at runtime without redeploying:
        # DEBUG shows full request events, INFO hides them
        logger.setLevel(get_param(f"{PARAM_PREFIX}/config/log-level"))
        logger.debug("Received event: %s", json.dumps(event))

        # Welcome endpoint
        if method == "GET" and resource == "/":
            app_name = get_param(f"{PARAM_PREFIX}/config/app-name")
            return response(200, {
                "message": f"Welcome to {app_name} API!"
            })

        # Student endpoints
        elif resource == "/students":

            if method == "POST":
                return create_student(get_body(event))

            elif method == "GET":
                query_params = event.get("queryStringParameters") or {}
                name = query_params.get("name")

                if name is not None and not name.strip():
                    return response(400, {
                        "error": "Name query parameter cannot be empty"
                    })

                if name is not None:
                    name = name.strip()

                return get_students(name)

        elif resource == "/students/{studentId}":

            student_id = path_parameters.get("studentId")

            if not student_id:
                return response(400, {
                    "error": "Student ID is required"
                })

            if method == "GET":
                return get_student(student_id)

            elif method == "PUT":
                return update_student(student_id, get_body(event))

            elif method == "DELETE":
                return delete_student(student_id)

        # Department endpoints
        elif resource == "/departments":

            if method == "POST":
                return create_department(get_body(event))

            elif method == "GET":
                return get_departments()

        elif resource == "/departments/{departmentId}":

            department_id = path_parameters.get("departmentId")

            if not department_id:
                return response(400, {
                    "error": "Department ID is required"
                })

            if method == "DELETE":
                return delete_department(department_id)

        return response(404, {
            "error": "Route not found",
            "method": method,
            "resource": resource
        })

    except json.JSONDecodeError:
        return response(400, {
            "error": "Invalid JSON request body"
        })

    except ClientError as error:
        logger.error("DynamoDB error: %s", error.response)

        return response(500, {
            "error": "Database operation failed"
        })

    except Exception:
        logger.exception("Unexpected error")

        return response(500, {
            "error": "Internal server error"
        })