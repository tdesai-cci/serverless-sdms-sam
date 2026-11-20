#!/usr/bin/env bash
# Full end-to-end test of the SDMS stack
set -u
API="https://thl6nrsj59.execute-api.ap-south-1.amazonaws.com/dev"
AWS="/home/ccdeveloper/.local/bin/aws"
POOL="ap-south-1_j9U4B09qw"
CLIENT="s6eqnaqkv2hdbjn33m2614upu"

TOKEN=$($AWS cognito-idp initiate-auth \
  --auth-flow USER_PASSWORD_AUTH \
  --client-id "$CLIENT" \
  --auth-parameters USERNAME=tanmay.desai.00608@gmail.com,PASSWORD=Tanmay12345 \
  --region ap-south-1 --profile company-dev \
  --query 'AuthenticationResult.IdToken' --output text)

echo "== 1. 401 without token (expect 401) =="
curl -s -o /dev/null -w "%{http_code}\n" -X POST "$API/departments" \
  -H 'Content-Type: application/json' -d '{"departmentName":"NoAuth"}'

echo "== 2. GET / (SSM app-name) =="
curl -s "$API/"

echo ""
echo "== 3. Create department =="
DEPT=$(curl -s -X POST "$API/departments" \
  -H "Authorization: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"departmentName":"Testing Dept","description":"created by e2e test"}')
echo "$DEPT"
DEPT_ID=$(echo "$DEPT" | sed -n 's/.*"departmentId": *"\([^"]*\)".*/\1/p')
echo "Extracted departmentId: $DEPT_ID"

echo "== 4. Create student (email = verified Gmail, expect 201) =="
curl -s -w "\nHTTP %{http_code}\n" -X POST "$API/students" \
  -H "Authorization: $TOKEN" -H 'Content-Type: application/json' \
  -d "{\"name\":\"E2E Test Student\",\"email\":\"tanmay.desai.00608@gmail.com\",\"departmentId\":\"$DEPT_ID\"}"

echo "== 5. Queue depth (expect 0 after worker drains it) =="
$AWS sqs get-queue-attributes \
  --queue-url https://sqs.ap-south-1.amazonaws.com/503694153160/test-sam-student-events \
  --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible \
  --region ap-south-1 --profile company-dev

echo "== 6. DLQ depth (expect 0) =="
$AWS sqs get-queue-attributes \
  --queue-url https://sqs.ap-south-1.amazonaws.com/503694153160/test-sam-student-events-dlq \
  --attribute-names ApproximateNumberOfMessages \
  --region ap-south-1 --profile company-dev
