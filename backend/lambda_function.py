"""
Civic Issue Reporter - single Lambda handling all API routes.

Routes (API Gateway HTTP API, payload format 2.0):
  POST  /issues                 -> create an issue, returns a presigned S3 upload URL for the photo
  GET   /issues                 -> list issues (optional ?status=open|in_progress|resolved)
  PATCH /issues/{id}            -> update the status of an issue

Environment variables:
  TABLE_NAME   DynamoDB table name           (e.g. CivicIssues)
  BUCKET_NAME  S3 bucket for issue photos    (e.g. civic-issue-photos-<yourname>)
"""

import json
import os
import uuid
import decimal
from datetime import datetime, timezone

import boto3
from boto3.dynamodb.conditions import Attr

dynamodb = boto3.resource("dynamodb")
s3 = boto3.client("s3")

TABLE_NAME = os.environ["TABLE_NAME"]
BUCKET_NAME = os.environ["BUCKET_NAME"]
table = dynamodb.Table(TABLE_NAME)

VALID_STATUSES = {"open", "in_progress", "resolved"}
VALID_CATEGORIES = {"pothole", "garbage", "streetlight", "water", "drainage", "other"}

CORS_HEADERS = {
    "Content-Type": "application/json",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Allow-Methods": "GET,POST,PATCH,OPTIONS",
}


class DecimalEncoder(json.JSONEncoder):
    def default(self, o):
        if isinstance(o, decimal.Decimal):
            return float(o) if o % 1 else int(o)
        return super().default(o)


def response(status, body):
    return {
        "statusCode": status,
        "headers": CORS_HEADERS,
        "body": json.dumps(body, cls=DecimalEncoder),
    }


def create_issue(event):
    try:
        data = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return response(400, {"error": "Body must be valid JSON"})

    title = (data.get("title") or "").strip()
    description = (data.get("description") or "").strip()
    category = (data.get("category") or "other").strip().lower()
    location = (data.get("location") or "").strip()
    content_type = data.get("photoContentType")  # e.g. image/jpeg, optional

    if not title or not location:
        return response(400, {"error": "title and location are required"})
    if len(title) > 120 or len(description) > 1000 or len(location) > 200:
        return response(400, {"error": "Input too long"})
    if category not in VALID_CATEGORIES:
        category = "other"

    issue_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()

    item = {
        "issueId": issue_id,
        "title": title,
        "description": description,
        "category": category,
        "location": location,
        "status": "open",
        "createdAt": now,
        "updatedAt": now,
    }

    upload_url = None
    if content_type in ("image/jpeg", "image/png", "image/webp"):
        ext = content_type.split("/")[1]
        photo_key = f"issues/{issue_id}.{ext}"
        item["photoKey"] = photo_key
        upload_url = s3.generate_presigned_url(
            "put_object",
            Params={
                "Bucket": BUCKET_NAME,
                "Key": photo_key,
                "ContentType": content_type,
            },
            ExpiresIn=300,
        )

    table.put_item(Item=item)

    return response(201, {"issue": item, "uploadUrl": upload_url})


def list_issues(event):
    params = event.get("queryStringParameters") or {}
    status = params.get("status")

    scan_kwargs = {}
    if status in VALID_STATUSES:
        scan_kwargs["FilterExpression"] = Attr("status").eq(status)

    result = table.scan(**scan_kwargs)
    items = result.get("Items", [])
    # (Scan is fine at demo scale. For production, add a GSI and Query instead.)

    for item in items:
        key = item.get("photoKey")
        if key:
            item["photoUrl"] = s3.generate_presigned_url(
                "get_object",
                Params={"Bucket": BUCKET_NAME, "Key": key},
                ExpiresIn=3600,
            )

    items.sort(key=lambda i: i.get("createdAt", ""), reverse=True)
    return response(200, {"issues": items, "count": len(items)})


def update_status(event):
    issue_id = (event.get("pathParameters") or {}).get("id")
    if not issue_id:
        return response(400, {"error": "Missing issue id"})

    try:
        data = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return response(400, {"error": "Body must be valid JSON"})

    new_status = data.get("status")
    if new_status not in VALID_STATUSES:
        return response(400, {"error": f"status must be one of {sorted(VALID_STATUSES)}"})

    try:
        result = table.update_item(
            Key={"issueId": issue_id},
            UpdateExpression="SET #s = :s, updatedAt = :u",
            ConditionExpression="attribute_exists(issueId)",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":s": new_status,
                ":u": datetime.now(timezone.utc).isoformat(),
            },
            ReturnValues="ALL_NEW",
        )
    except dynamodb.meta.client.exceptions.ConditionalCheckFailedException:
        return response(404, {"error": "Issue not found"})

    return response(200, {"issue": result["Attributes"]})


def lambda_handler(event, context):
    method = event.get("requestContext", {}).get("http", {}).get("method", "")
    route = event.get("routeKey", "")
    print(f"Request: {route}")  # shows up in CloudWatch Logs

    if method == "OPTIONS":
        return response(200, {})

    try:
        if route == "POST /issues":
            return create_issue(event)
        if route == "GET /issues":
            return list_issues(event)
        if route == "PATCH /issues/{id}":
            return update_status(event)
        return response(404, {"error": "Route not found"})
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: {exc}")
        return response(500, {"error": "Internal server error"})
