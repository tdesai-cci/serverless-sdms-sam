import os
from urllib.parse import urljoin

import boto3
import pytest
import requests

"""
Integration tests - run against a DEPLOYED SDMS stack (real API Gateway + Lambda + DynamoDB).

Usage (after `sam deploy`):

    export AWS_SAM_STACK_NAME=test-sam
    pytest tests/integration

The stack name is used to read the ApiUrl output from CloudFormation.
Alternatively, set AWS_SAM_API_URL directly (e.g. for your console-deployed API):

    export AWS_SAM_API_URL=https://<api-id>.execute-api.ap-south-1.amazonaws.com/dev
    pytest tests/integration

If neither variable is set, these tests SKIP (they never fail the suite).
"""


def _stack_api_url() -> str:
    """Read the ApiUrl output from the deployed CloudFormation stack."""
    stack_name = os.environ.get("AWS_SAM_STACK_NAME")
    if not stack_name:
        pytest.skip("AWS_SAM_STACK_NAME not set - skipping integration tests")

    client = boto3.client("cloudformation")
    try:
        response = client.describe_stacks(StackName=stack_name)
    except Exception as error:
        pytest.skip(f"Cannot find stack '{stack_name}' - has it been deployed? ({error})")

    outputs = response["Stacks"][0].get("Outputs", [])
    api_outputs = [o for o in outputs if o["OutputKey"] == "ApiUrl"]

    if not api_outputs:
        pytest.skip(f"ApiUrl output not found in stack '{stack_name}'")

    return api_outputs[0]["OutputValue"].rstrip("/")


def _base_url() -> str:
    """Resolve the API base URL from env override or the deployed stack."""
    url = os.environ.get("AWS_SAM_API_URL")
    if url:
        return url.rstrip("/")
    return _stack_api_url()


class TestPublicEndpoints:
    """These routes are unauthenticated in the template (Auth: Authorizer: NONE)."""

    def test_welcome(self):
        response = requests.get(urljoin(_base_url(), "/"), timeout=10)

        assert response.status_code == 200
        assert "Welcome" in response.json()["message"]

    def test_list_students(self):
        response = requests.get(urljoin(_base_url(), "/students"), timeout=10)

        assert response.status_code == 200
        body = response.json()
        assert "students" in body
        assert "count" in body

    def test_list_departments(self):
        response = requests.get(urljoin(_base_url(), "/departments"), timeout=10)

        assert response.status_code == 200
        assert "departments" in response.json()


class TestProtectedEndpoints:
    """
    Write routes require a Cognito authorizer.
    Without a token, API Gateway must reject them BEFORE Lambda runs.
    This validates the auth gate itself - no Cognito credentials needed.
    """

    def test_create_student_without_token_is_rejected(self):
        response = requests.post(
            urljoin(_base_url(), "/students"),
            json={"name": "X", "email": "x@example.com", "departmentId": "d1"},
            timeout=10,
        )

        assert response.status_code == 401

    def test_delete_department_without_token_is_rejected(self):
        response = requests.delete(
            urljoin(_base_url(), "/departments/some-id"),
            timeout=10,
        )

        assert response.status_code == 401
