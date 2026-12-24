import json
import os
import urllib.parse
import uuid
from datetime import datetime, timezone

import boto3

rekognition = boto3.client("rekognition")
s3 = boto3.client("s3")

RESULTS_PREFIX = os.getenv("RESULTS_PREFIX", "results/")
CONFIDENCE_THRESHOLD = float(os.getenv("CONFIDENCE_THRESHOLD", "75"))


def lambda_handler(event, context):
    processed = []
    for record in event.get("Records", []):
        if record.get("eventSource") != "aws:s3":
            continue
        bucket = record["s3"]["bucket"]["name"]
        key = urllib.parse.unquote_plus(record["s3"]["object"]["key"])
        if key.startswith(RESULTS_PREFIX) or key.startswith("athena-results/"):
            continue

        response = rekognition.detect_moderation_labels(
            Image={"S3Object": {"Bucket": bucket, "Name": key}},
            MinConfidence=CONFIDENCE_THRESHOLD,
        )
        labels = response.get("ModerationLabels", [])
        top = max(labels, key=lambda item: item.get("Confidence", 0), default=None)
        result = {
            "record_id": str(uuid.uuid4()),
            "bucket": bucket,
            "image_key": key,
            "processed_at": datetime.now(timezone.utc).isoformat(),
            "moderation_status": "REVIEW_REQUIRED" if labels else "NO_LABELS_DETECTED",
            "label_count": len(labels),
            "top_label": top.get("Name", "") if top else "",
            "top_confidence": round(float(top.get("Confidence", 0)), 2) if top else 0.0,
            "labels": [
                {
                    "name": label.get("Name", ""),
                    "parent_name": label.get("ParentName", ""),
                    "confidence": round(float(label.get("Confidence", 0)), 2),
                }
                for label in labels
            ],
        }
        result_key = f"{RESULTS_PREFIX}{result['record_id']}.json"
        s3.put_object(
            Bucket=bucket,
            Key=result_key,
            Body=json.dumps(result).encode("utf-8"),
            ContentType="application/json",
            ServerSideEncryption="AES256",
        )
        processed.append({"image_key": key, "result_key": result_key, "status": result["moderation_status"]})

    return {"statusCode": 200, "body": json.dumps({"processed": processed})}
