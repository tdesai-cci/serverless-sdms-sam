#!/usr/bin/env bash
# Show recent EmailWorker + API Lambda logs
AWS="/home/ccdeveloper/.local/bin/aws"
START=$(( ($(date +%s) - 1800) * 1000 ))   # last 30 minutes

# Discover actual log group names (function names have random suffixes)
WORKER_GROUP=$($AWS logs describe-log-groups \
  --region ap-south-1 --profile company-dev \
  --log-group-name-prefix /aws/lambda/test-sam-EmailWorker \
  --query 'logGroups[0].logGroupName' --output text)
API_GROUP=$($AWS logs describe-log-groups \
  --region ap-south-1 --profile company-dev \
  --log-group-name-prefix /aws/lambda/test-sam-SdmsFunction \
  --query 'logGroups[0].logGroupName' --output text)

echo "== EmailWorker logs: $WORKER_GROUP (last 30 min) =="
$AWS logs filter-log-events \
  --log-group-name "$WORKER_GROUP" \
  --start-time "$START" \
  --region ap-south-1 --profile company-dev \
  --query 'events[].message' --output text

echo ""
echo "== API Lambda: errors only (last 30 min) =="
$AWS logs filter-log-events \
  --log-group-name "$API_GROUP" \
  --start-time "$START" \
  --filter-pattern '?ERROR ?Exception ?"DynamoDB error"' \
  --region ap-south-1 --profile company-dev \
  --query 'events[].message' --output text
