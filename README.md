# CivicPulse - Serverless Civic Issue Reporter (AWS)

Citizens report local problems (potholes, garbage, broken streetlights, water, drainage) with an
optional photo, and anyone can track and update the status until the issue is resolved.
Built 100% serverless on the AWS free tier.

## Architecture

```
Browser (static site on S3)
        |
        v
API Gateway (HTTP API)
        |
        v
AWS Lambda (Python 3.12)  ---->  DynamoDB (CivicIssues table)
        |
        +-----------------------> S3 (photo bucket, presigned URLs)
        |
        +-----------------------> CloudWatch Logs
IAM role: least-privilege access to only the table, bucket prefix and logs
```

| Service | Purpose |
|---|---|
| S3 (website bucket) | Hosts `frontend/index.html` |
| API Gateway (HTTP API) | `POST /issues`, `GET /issues`, `PATCH /issues/{id}` |
| Lambda | All business logic, validation, presigned URL generation |
| DynamoDB | Stores issues (partition key `issueId`) |
| S3 (photo bucket) | Stores issue photos, uploaded directly from the browser via presigned URL |
| IAM | Execution role with least-privilege policy (`infra/lambda-policy.json`) |
| CloudWatch | Lambda logs and debugging |

## API

| Method | Route | Body | Result |
|---|---|---|---|
| POST | `/issues` | `{title, location, category, description, photoContentType?}` | `201` issue + optional `uploadUrl` |
| GET | `/issues?status=open` | - | `200` list of issues (newest first) |
| PATCH | `/issues/{id}` | `{status: open / in_progress / resolved}` | `200` updated issue |

## Deploy guide (AWS Console, about 45 minutes)

Use one region throughout (for example `ap-south-1` Mumbai).

### 0. Safety first
Billing -> **Budgets** -> create a monthly cost budget of **$1** with an email alert.

### 1. DynamoDB table
- DynamoDB -> Create table
- Name: `CivicIssues`, partition key: `issueId` (String)
- Capacity: **On-demand**

### 2. S3 photo bucket
- Create bucket, e.g. `civic-issue-photos-<yourname>` (keep **Block all public access ON**)
- Permissions -> CORS -> paste `infra/photo-bucket-cors.json`

### 3. IAM role for Lambda
- IAM -> Policies -> Create policy -> JSON -> paste `infra/lambda-policy.json`
  and replace `REGION`, `ACCOUNT_ID` and `YOUR_PHOTO_BUCKET`. Name it `CivicIssuesLambdaPolicy`.
- IAM -> Roles -> Create role -> AWS service -> Lambda -> attach `CivicIssuesLambdaPolicy`.
  Name it `CivicIssuesLambdaRole`.

### 4. Lambda function
- Lambda -> Create function -> name `civic-issues-api`, runtime **Python 3.12**,
  use the existing role `CivicIssuesLambdaRole`
- Paste `backend/lambda_function.py` into the code editor and **Deploy**
- Configuration -> Environment variables:
  - `TABLE_NAME` = `CivicIssues`
  - `BUCKET_NAME` = your photo bucket name

### 5. API Gateway
- API Gateway -> Create API -> **HTTP API** -> Build
- Integration: Lambda -> `civic-issues-api`
- Routes: `POST /issues`, `GET /issues`, `PATCH /issues/{id}`, `OPTIONS /issues`, `OPTIONS /issues/{id}`
  (all pointing to the same Lambda)
- CORS: allow origin `*`, methods `GET,POST,PATCH,OPTIONS`, header `Content-Type`
- Copy the **Invoke URL**

Quick test:
```bash
curl -X POST "$API/issues" -H "Content-Type: application/json" \
  -d '{"title":"Pothole","location":"Anna Nagar, Madurai","category":"pothole"}'
curl "$API/issues"
```

### 6. Frontend on S3
- Edit `frontend/index.html` and set `API_URL` to your Invoke URL
- Create a second bucket, e.g. `civicpulse-web-<yourname>`
- Properties -> **Static website hosting** -> enable, index document `index.html`
- Permissions -> turn off Block public access for this bucket only, and add this bucket policy:
```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": "*",
    "Action": "s3:GetObject",
    "Resource": "arn:aws:s3:::civicpulse-web-<yourname>/*"
  }]
}
```
- Upload `index.html` -> open the **Bucket website endpoint** URL

### 7. Evidence for your submission
- Live website endpoint URL
- GitHub repo link
- 2-minute screen recording: submit an issue with a photo, change its status, then show the
  DynamoDB item, the S3 photo, the Lambda function and CloudWatch logs

## Security notes / possible improvements
- Photos are private; they are read through short-lived presigned URLs
- Add **Amazon Cognito** so only logged-in users can report or update
- Add **CloudFront + HTTPS** in front of the website bucket
- Replace the DynamoDB `Scan` with a GSI on `status` + `createdAt`
- Add **SNS** email notification when a new issue is created
- Manage everything with AWS SAM or Terraform (infrastructure as code)

## Cleanup
Delete API Gateway, Lambda, both S3 buckets (empty them first), the DynamoDB table, and the IAM role/policy.
