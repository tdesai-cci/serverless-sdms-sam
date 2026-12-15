# SDMS — Student & Department Management System (AWS SAM)

A serverless CRUD API on AWS, built with the **AWS SAM** framework: public reads,
Cognito-authenticated writes, DynamoDB storage, and an async welcome-email pipeline
(SQS → Lambda → SES) with a dead-letter queue and runtime configuration in
SSM Parameter Store.

```
                 ┌──────────────────────────────────────────────────────────────┐
                 │  AWS Cloud · ap-south-1 · stack: test-sam                    │
                 │                                                              │
  Client ──login─► Cognito User Pool                                            │
    │                ▲ JWT                                                      │
    └──HTTPS────────►│ API Gateway ──► API Lambda ──► DynamoDB (students /      │
                     │  (authorizer)      │            departments)            │
                     └────────────────────│                                    │
                                          │ event (fire-and-forget)            │
                                          ▼                                    │
                              SQS (student-events) ──► Email Worker ──► SES ──► inbox
                                    │  ▲                                          │
                                    │  └── retries ×5                              │
                                    ▼                                              │
                              DLQ (dead-letter)                                   │
                                                                                  │
  SSM Parameter Store ──config──► API Lambda + Email Worker (60s cache, no deploy)│
                 └──────────────────────────────────────────────────────────────┘
```

**Design highlights**

| Feature | Why |
|---|---|
| `GET` routes public, all writes require a Cognito JWT | Reads are safe to expose; writes are protected |
| Single API Lambda routes all paths | Simple, one handler, one deploy unit |
| SQS between "create" and "email" | API responds in ~100ms; email speed never blocks a write |
| DLQ after 5 failed attempts | Poison messages are parked, never retried forever |
| Config in SSM Parameter Store | Change log level / email copy at runtime — no redeploy |
| On-demand DynamoDB tables | Zero capacity planning, pay per request |

---

## Project structure

```
test-sam/
├── template.yaml              # SAM template: API, Lambdas, DynamoDB, SQS, DLQ, SES, SSM, Cognito
├── samconfig.toml             # baked-in deploy config (stack, region, profile, tags, params)
├── sdms_handler/              # CodeUri — zipped into BOTH Lambdas
│   ├── app.py                 # API Lambda: router + CRUD (Handler: app.lambda_handler)
│   ├── email_worker.py        # Email Worker: SQS → SES (Handler: email_worker.lambda_handler)
│   ├── sdms_config.py         # shared SSM reader with 60s TTL cache (imported by both)
│   └── requirements.txt       # empty — no runtime dependencies, no Docker needed
├── tests/
│   ├── unit/test_handler.py   # 12 moto tests, run offline
│   └── integration/           # hits the deployed API
├── scripts/
│   ├── e2e_test.sh            # full end-to-end test (auth → CRUD → queue → DLQ)
│   └── check_worker_logs.sh   # tail EmailWorker + API logs
└── README.md
```

---

## Prerequisites

* **AWS CLI v2** and **SAM CLI** installed
* **Python 3.12**
* An AWS **SSO profile** named `company-dev` (all commands below assume it)
* ❌ **No Docker needed** — `requirements.txt` is empty, so builds run locally

---

## Run the application — full walkthrough

All commands are run from the project root (in WSL: `/mnt/d/Projects/Learning/sam-test/test-sam`).

### 1. Log in to AWS (SSO)

```bash
aws sso login --profile company-dev
```

### 2. Run the unit tests (offline, no AWS needed)

```bash
python -m pytest tests/unit -v
```

Expected: **12 passed**. These use [moto](https://github.com/getmoto/moto) to mock
DynamoDB, SQS and SSM in-process.

### 3. Validate, build, deploy

```bash
sam validate        # lint the template (lint = true in samconfig.toml)
sam build           # cached = true in samconfig — no --use-container needed
sam deploy          # confirm the changeset with: y
```

`samconfig.toml` supplies everything: stack `test-sam`, region `ap-south-1`, profile
`company-dev`, tag `Project=SDMS`, and parameters `StageName=dev` /
`SesFromEmail=tanmay.desai.00608@gmail.com` — so no flags are required.

> **Golden rule:** `sam deploy` reads `.aws-sam/build/template.yaml`.
> Always run `sam build` after *any* template or code change.

### 4. Grab the stack outputs

```bash
aws cloudformation describe-stacks --stack-name test-sam \
  --region ap-south-1 --profile company-dev \
  --query 'Stacks[0].Outputs[].{Key:OutputKey,Value:OutputValue}' --output table
```
For Aws Cloudshell:
`aws cloudformation describe-stacks --stack-name sdms-dev   --region ap-south-1 --query 'Stacks[0].Outputs[].{Key:OutputKey,Value:OutputValue}' --output table`

Save these three — everything below references them:

| Output | Used for |
|---|---|
| `ApiUrl` | base URL for all curl / Postman calls |
| `UserPoolId` | creating the Cognito user |
| `UserPoolClientId` | `initiate-auth` (Postman "Get Token" too) |

### 5. Verify the SES sender (once per fresh deploy)

Creating `SesEmailIdentity` sent a verification email to
`tanmay.desai.00608@gmail.com` — **click the "Verify email address" link in that
inbox**, then confirm:

```bash
aws ses get-identity-verification-attributes \
  --identities tanmay.desai.00608@gmail.com \
  --region ap-south-1 --profile company-dev
```

Expect `"VerificationStatus": "Success"`.

> SES is in **sandbox**: recipients must be verified too. For demos, use the same
> verified Gmail address as the test student's email.

### 6. Create a Cognito user (two-step)

```bash
# Step A — create with a temporary password
aws cognito-idp admin-create-user --user-pool-id <USER_POOL_ID> \
  --username tanmay.desai.00608@gmail.com --temporary-password 'Tanmay12345' \
  --region ap-south-1 --profile company-dev

# Step B — make it permanent (required: admin-create-user always starts FORCE_CHANGE_PASSWORD,
# and admin-create-user has no flag to skip it)
aws cognito-idp admin-set-user-password --user-pool-id <USER_POOL_ID> \
  --username tanmay.desai.00608@gmail.com --password 'Tanmay12345' --permanent \
  --region ap-south-1 --profile company-dev
```

### 7. Get an auth token

```bash
aws cognito-idp initiate-auth --auth-flow USER_PASSWORD_AUTH \
  --client-id <USER_POOL_CLIENT_ID> \
  --auth-parameters USERNAME=tanmay.desai.00608@gmail.com,PASSWORD=Tanmay12345 \
  --region ap-south-1 --profile company-dev \
  --query 'AuthenticationResult.IdToken' --output text
```

A long `eyJ...` string = success. Save it:

```bash
TOKEN="eyJ..."          # paste the IdToken here
API="<API_URL>"         # paste the ApiUrl output here, e.g. https://xxxx.execute-api.ap-south-1.amazonaws.com/dev
```

### 8. Test the API

```bash
# --- Public reads (no token) ---
curl -s $API/                       # welcome message, app name comes from SSM
curl -s $API/students               # 200 + list
curl -s $API/departments            # 200 + list

# --- Writes are protected: missing token → 401 ---
curl -s -o /dev/null -w '%{http_code}\n' -X POST $API/departments \
  -H 'Content-Type: application/json' -d '{"departmentName":"NoAuth"}'

# --- Authenticated writes (token goes RAW in Authorization — no "Bearer " prefix) ---
curl -s -X POST $API/departments \
  -H "Authorization: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"departmentName":"Computer Science","description":"demo dept"}'

curl -s -X POST $API/students \
  -H "Authorization: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"Ada Lovelace","email":"tanmay.desai.00608@gmail.com","departmentId":"<ID from previous call>"}'
```

The student `POST` returns `201` **immediately** — the email is still queued.

### 9. Watch the async pipeline

```bash
# Worker logs — expect: "Welcome email sent to tanmay.desai.00608@gmail.com (...)"
sam logs -n EmailWorkerFunction --stack-name test-sam --tail

# Queue and DLQ should both drain to 0
aws sqs get-queue-attributes --queue-url <StudentEventsQueueUrl> \
  --attribute-names ApproximateNumberOfMessages --region ap-south-1 --profile company-dev
aws sqs get-queue-attributes --queue-url <StudentEventsDLQUrl> \
  --attribute-names ApproximateNumberOfMessages --region ap-south-1 --profile company-dev
```

Then check the inbox for **"Welcome to SDMS, Ada Lovelace!"** 📧

### 10. Change config at runtime — no redeploy (SSM demo)

```bash
# Change the app name
aws ssm put-parameter --name /sdms/dev/config/app-name --type String \
  --value 'My Demo App' --overwrite --region ap-south-1 --profile company-dev

# Within ~60s (cache TTL) the API answers with the new name:
curl -s $API/
# → {"message": "Welcome to My Demo App API!"}

# Revert
aws ssm put-parameter --name /sdms/dev/config/app-name --type String \
  --value 'Student and Department Management System' --overwrite \
  --region ap-south-1 --profile company-dev
```

Other tunables: `/sdms/dev/config/log-level` (`INFO` → `DEBUG` dumps full request
events), `/sdms/dev/email/welcome-subject` and `/sdms/dev/email/welcome-template`
(next email uses the new wording).

> ⚠️ These values are CloudFormation-managed — your console/CLI edits are runtime
> tuning only and **revert to template defaults on the next `sam deploy`**.

### 11. (Optional) Postman

1. Collection variable `baseUrl` = `ApiUrl` output, `basePath` = `dev`
2. **Get Token** request: `POST` via `InitiateAuth`, `USER_PASSWORD_AUTH`,
   `ClientId` = `UserPoolClientId` output, body:
   ```json
   {"AuthFlow":"USER_PASSWORD_AUTH","ClientId":"<USER_POOL_CLIENT_ID>",
    "AuthParameters":{"USERNAME":"tanmay.desai.00608@gmail.com","PASSWORD":"Tanmay12345"}}
   ```
3. Collection auth: **API Key-type / raw token** = `{{token}}` → sent as
   `Authorization: <IdToken>` (no `Bearer` prefix — that's what the API Gateway
   Cognito authorizer expects)

---

## Tests

```bash
# Unit tests — offline, mocked with moto
python -m pytest tests/unit -v

# Integration tests — need the stack deployed
AWS_SAM_STACK_NAME="test-sam" python -m pytest tests/integration -v
```

---

## Cleanup

```bash
sam delete
```

Answer the prompts:

* **Delete the stack test-sam?** → `y`
* **Delete the artifact bucket?** → `n` (safe to keep — other stacks may share it)

Confirm it's gone (it should error):

```bash
aws cloudformation describe-stacks --stack-name test-sam \
  --region ap-south-1 --profile company-dev
# ValidationError: Stack ... does not exist  ✅
```

**What a fresh `sam delete` + `sam deploy` cycle resets:**

* New API URL → update Postman `baseUrl`
* New user pool + client → update `ClientId`, re-create the user (step 6)
* Cognito users are deleted with the pool → re-provision before demoing
* SSM values revert to template defaults
* SES identity is recreated → **click a new verification email** (step 5)
* Orphan stacks/resources *not* in this template are untouched —
  `sam delete` only removes what's in `test-sam`

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `401` on writes | Token missing/expired — re-run step 7; remember: **raw token, no `Bearer`** |
| `403` / `NotAuthorizedException` on login | User in `FORCE_CHANGE_PASSWORD` — run step 6B (`admin-set-user-password --permanent`) |
| Email never arrives | 1) SES link not clicked (step 5) 2) recipient not verified (sandbox) 3) check worker logs (step 9) |
| Messages piling in DLQ | `sam logs -n EmailWorkerFunction` — the exception is logged per message; fix, then redrive |
| `GET /` returns stale name | 60s SSM cache TTL working as designed — wait it out |
| Deploy says changes but old code runs | You skipped `sam build` — build, then deploy again |

---

## Resources

* [AWS SAM developer guide](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/what-is-sam.html)
* [SAM template: `AWS::Serverless::Function`](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/sam-resource-function.html)
* [Lambda SQS event source mapping](https://docs.aws.amazon.com/lambda/latest/dg/with-sqs.html)
* [Amazon SES sending authorization](https://docs.aws.amazon.com/ses/latest/dg/sending-authorization.html)
* [SSM Parameter Store](https://docs.aws.amazon.com/systems-manager/latest/userguide/systems-manager-parameter-store.html)
