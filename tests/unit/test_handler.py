import importlib
import json
import os
import sys

import boto3
import pytest
from moto import mock_aws

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), "..", "..", "sdms_handler")
)


def make_event(method, resource, body=None, path=None, query=None, raw_body=None):
    if raw_body is not None:
        body_value = raw_body
    elif body is not None:
        body_value = json.dumps(body)
    else:
        body_value = None

    return {
        "httpMethod": method,
        "resource": resource,
        "pathParameters": path,
        "queryStringParameters": query,
        "body": body_value,
    }


def call(app, *args, **kwargs):
    result = app.lambda_handler(make_event(*args, **kwargs), None)
    return result["statusCode"], json.loads(result["body"])


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("STUDENTS_TABLE", "students")
    monkeypatch.setenv("DEPARTMENTS_TABLE", "departments")
    monkeypatch.setenv("SDMS_PARAM_PREFIX", "/sdms/dev")

    with mock_aws():
        dynamodb = boto3.resource("dynamodb")
        dynamodb.create_table(
            TableName="students",
            KeySchema=[{"AttributeName": "studentId", "KeyType": "HASH"}],
            AttributeDefinitions=[
                {"AttributeName": "studentId", "AttributeType": "S"}
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        dynamodb.create_table(
            TableName="departments",
            KeySchema=[{"AttributeName": "departmentId", "KeyType": "HASH"}],
            AttributeDefinitions=[
                {"AttributeName": "departmentId", "AttributeType": "S"}
            ],
            BillingMode="PAY_PER_REQUEST",
        )

        # SQS queue + SSM parameters the app reads at runtime
        # (in AWS these are created by CloudFormation)
        queue_url = boto3.client("sqs").create_queue(
            QueueName="student-events"
        )["QueueUrl"]
        monkeypatch.setenv("STUDENT_EVENTS_QUEUE_URL", queue_url)

        ssm = boto3.client("ssm")
        ssm.put_parameter(
            Name="/sdms/dev/config/log-level", Value="INFO", Type="String"
        )
        ssm.put_parameter(
            Name="/sdms/dev/config/app-name",
            Value="Student and Department Management System",
            Type="String",
        )

        import app as app_module

        yield importlib.reload(app_module)


def create_department(app, name="Computer Engineering"):
    status, data = call(app, "POST", "/departments", body={"departmentName": name})
    assert status == 201
    return data["department"]["departmentId"]


def create_student(app, department_id, name="Amit Verma", email="amit@example.com"):
    status, data = call(
        app,
        "POST",
        "/students",
        body={"name": name, "email": email, "departmentId": department_id},
    )
    assert status == 201
    return data["student"]["studentId"]


def test_welcome(app):
    status, data = call(app, "GET", "/")
    assert status == 200
    assert "Welcome" in data["message"]


def test_create_and_get_student(app):
    department_id = create_department(app)
    student_id = create_student(app, department_id)

    status, data = call(
        app, "GET", "/students/{studentId}", path={"studentId": student_id}
    )
    assert status == 200
    assert data["student"]["email"] == "amit@example.com"


def test_invalid_email_returns_400(app):
    department_id = create_department(app)
    status, data = call(
        app,
        "POST",
        "/students",
        body={"name": "X", "email": "not-an-email", "departmentId": department_id},
    )
    assert status == 400
    assert data["error"] == "Invalid email address"


def test_unknown_department_returns_400(app):
    status, data = call(
        app,
        "POST",
        "/students",
        body={"name": "X", "email": "x@example.com", "departmentId": "missing"},
    )
    assert status == 400
    assert data["error"] == "Department does not exist"


def test_invalid_json_returns_400(app):
    status, data = call(app, "POST", "/students", raw_body="not json")
    assert status == 400
    assert data["error"] == "Invalid JSON request body"


def test_non_object_json_returns_400(app):
    status, _ = call(app, "POST", "/students", raw_body="[]")
    assert status == 400


def test_update_student(app):
    department_id = create_department(app)
    student_id = create_student(app, department_id)

    status, data = call(
        app,
        "PUT",
        "/students/{studentId}",
        path={"studentId": student_id},
        body={"email": "new@example.com"},
    )
    assert status == 200
    assert data["student"]["email"] == "new@example.com"
    assert data["student"]["name"] == "Amit Verma"


def test_update_missing_student_returns_404(app):
    status, data = call(
        app,
        "PUT",
        "/students/{studentId}",
        path={"studentId": "does-not-exist"},
        body={"name": "X"},
    )
    assert status == 404
    assert data["error"] == "Student not found"


def test_delete_department_with_students_returns_409(app):
    department_id = create_department(app)
    student_id = create_student(app, department_id)

    status, _ = call(
        app,
        "DELETE",
        "/departments/{departmentId}",
        path={"departmentId": department_id},
    )
    assert status == 409

    call(app, "DELETE", "/students/{studentId}", path={"studentId": student_id})

    status, _ = call(
        app,
        "DELETE",
        "/departments/{departmentId}",
        path={"departmentId": department_id},
    )
    assert status == 200


def test_search_students_by_name(app):
    department_id = create_department(app)
    create_student(app, department_id, "Amit Verma", "amit@example.com")
    create_student(app, department_id, "Rahul Sharma", "rahul@example.com")

    status, data = call(app, "GET", "/students", query={"name": "AMI"})
    assert status == 200
    assert data["count"] == 1
    assert data["students"][0]["name"] == "Amit Verma"

    status, data = call(app, "GET", "/students", query={"name": "nobody"})
    assert status == 200
    assert data["count"] == 0


def test_empty_name_query_returns_400(app):
    status, _ = call(app, "GET", "/students", query={"name": "  "})
    assert status == 400


def test_unknown_route_returns_404(app):
    status, _ = call(app, "GET", "/nothing")
    assert status == 404