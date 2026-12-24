import os
import time
from datetime import datetime, timezone

import boto3
import pandas as pd
import streamlit as st
from botocore.exceptions import ClientError, NoCredentialsError

st.set_page_config(
    page_title="Image Moderation | Admin",
    page_icon="🛡️",
    layout="wide"
)

BUCKET = os.getenv(
    "MODERATION_BUCKET",
    st.secrets.get("aws", {}).get("bucket", "")
)
REGION = os.getenv(
    "AWS_REGION",
    st.secrets.get("aws", {}).get("region", "ap-south-1")
)

@st.cache_resource
def aws_clients():
    session = boto3.Session(region_name=REGION)
    s3 = session.client("s3")
    dynamodb = session.resource("dynamodb")
    table = dynamodb.Table("ImageModerationResults")
    return s3, table

st.title("🛡️ Cloud-Based Automated Image Moderation")
st.caption("Amazon S3 · AWS Lambda · Amazon Rekognition · DynamoDB · Streamlit")

if not BUCKET:
    st.error("S3 bucket is not configured.")
    st.stop()

try:
    s3, table = aws_clients()

    tab_upload, tab_dashboard, tab_history, tab_help = st.tabs([
        "Upload image",
        "Dashboard",
        "Moderation history",
        "About"
    ])

    with tab_upload:
        st.subheader("Submit an image for moderation")

        uploaded = st.file_uploader(
            "Choose an image",
            type=["jpg", "jpeg", "png", "webp"]
        )

        if uploaded and st.button("Upload and analyze", type="primary"):
            safe_name = os.path.basename(uploaded.name).replace(" ", "_")
            key = (
                f"uploads/{datetime.now(timezone.utc):%Y/%m/%d}/"
                f"{int(time.time())}_{safe_name}"
            )

            s3.put_object(
                Bucket=BUCKET,
                Key=key,
                Body=uploaded.getvalue(),
                ContentType=uploaded.type or "application/octet-stream",
                ServerSideEncryption="AES256"
            )

            st.success("Image uploaded! Lambda will analyze it automatically.")
            st.code(f"s3://{BUCKET}/{key}")
            st.info("Check Moderation history after a few moments.")

    with tab_dashboard:
        st.subheader("Moderation overview")

        if st.button("Refresh dashboard"):
            st.cache_data.clear()

        @st.cache_data(ttl=15)
        def get_results():
            response = table.scan()
            items = response.get("Items", [])

            while response.get("LastEvaluatedKey"):
                response = table.scan(
                    ExclusiveStartKey=response["LastEvaluatedKey"]
                )
                items.extend(response.get("Items", []))

            return items

        items = get_results()
        df = pd.DataFrame(items)

        if df.empty:
            st.info("No moderation results yet.")
        else:
            total = len(df)
            flagged = int((df["status"] == "Unsafe").sum())
            safe = total - flagged

            c1, c2, c3 = st.columns(3)
            c1.metric("Images analyzed", total)
            c2.metric("Flagged images", flagged)
            c3.metric("Safe images", safe)

            st.bar_chart(df["status"].value_counts())
            st.dataframe(df, use_container_width=True, hide_index=True)

    with tab_history:
        st.subheader("Recent moderation results")

        if st.button("Refresh history"):
            st.cache_data.clear()

        history_items = get_results()

        if not history_items:
            st.info("No results available yet.")
        else:
            history_df = pd.DataFrame(history_items)

            if "created_at" in history_df.columns:
                history_df = history_df.sort_values(
                    "created_at", ascending=False
                )

            st.dataframe(
                history_df,
                use_container_width=True,
                hide_index=True
            )

    with tab_help:
        st.subheader("How decisions work")

        st.write(
            "Amazon Rekognition detects moderation labels. "
            "Lambda saves the results in DynamoDB."
        )

        st.write(
            "Images with detected labels are marked Unsafe. "
            "Images without detected labels are marked Safe."
        )

        st.warning(
            "AI moderation can make mistakes. Human review is recommended."
        )

        st.write("Authentication is currently disabled.")

except NoCredentialsError:
    st.error("AWS credentials not found. Check your AWS credentials.")

except ClientError as exc:
    st.error(
        f"AWS error: {exc.response.get('Error', {}).get('Message', str(exc))}"
    )

except Exception as exc:
    st.error(f"Unable to load the moderation app: {exc}")