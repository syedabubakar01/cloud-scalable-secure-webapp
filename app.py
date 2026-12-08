"""Demo web application for the cloud-based scalable and secure deployment project.

* Presentation: Flask app served by gunicorn behind Nginx (see terraform/templates/user_data.sh.tftpl)
* Data tier   : Amazon RDS for MySQL in private subnets, reached over TLS
* Secrets     : DB credentials are read from AWS Secrets Manager using the instance's IAM role
                (nothing is hard-coded and no access keys are stored on the server)
* Static files: kept in a private S3 bucket and served through short-lived pre-signed URLs
"""
import json
import logging
import os
import urllib.request
from pathlib import Path

import boto3
import pymysql
import pymysql.cursors
from botocore.config import Config
from flask import Flask, jsonify, redirect, render_template, request, url_for

BASE_DIR = Path(__file__).resolve().parent

# ---------------------------------------------------------------- configuration
AWS_REGION = os.getenv("AWS_REGION", "ap-south-1")
S3_BUCKET = os.getenv("S3_BUCKET", "")
DB_HOST = os.getenv("DB_HOST", "")
DB_PORT = int(os.getenv("DB_PORT", "3306"))
DB_NAME = os.getenv("DB_NAME", "webapp")
DB_SECRET_ARN = os.getenv("DB_SECRET_ARN", "")
DB_USER = os.getenv("DB_USER", "")          # local development only
DB_PASSWORD = os.getenv("DB_PASSWORD", "")  # local development only
RDS_CA_BUNDLE = os.getenv("RDS_CA_BUNDLE", str(BASE_DIR / "global-bundle.pem"))

MAX_COMPUTE_N = 200_000

app = Flask(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("webapp")

_boto_cfg = Config(region_name=AWS_REGION, signature_version="s3v4",
                   s3={"addressing_style": "virtual"})
_s3 = boto3.client("s3", config=_boto_cfg) if S3_BUCKET else None
_secrets = boto3.client("secretsmanager", region_name=AWS_REGION) if DB_SECRET_ARN else None

_credentials = {}
_schema_ready = False


# ------------------------------------------------------------ instance metadata
def _imds(path):
    """Read a value from the EC2 metadata service (IMDSv2)."""
    try:
        token_req = urllib.request.Request(
            "http://169.254.169.254/latest/api/token", method="PUT",
            headers={"X-aws-ec2-metadata-token-ttl-seconds": "21600"})
        token = urllib.request.urlopen(token_req, timeout=1).read().decode()
        req = urllib.request.Request(
            f"http://169.254.169.254/latest/meta-data/{path}",
            headers={"X-aws-ec2-metadata-token": token})
        return urllib.request.urlopen(req, timeout=1).read().decode()
    except Exception:  # not running on EC2 (e.g. local development)
        return "local"


INSTANCE_ID = _imds("instance-id")
AVAILABILITY_ZONE = _imds("placement/availability-zone")


# --------------------------------------------------------------------- database
def _load_credentials(force=False):
    if _credentials and not force:
        return _credentials
    if _secrets:
        secret = json.loads(_secrets.get_secret_value(SecretId=DB_SECRET_ARN)["SecretString"])
        _credentials.update(user=secret["username"], password=secret["password"])
    else:
        _credentials.update(user=DB_USER, password=DB_PASSWORD)
    return _credentials


def _connect(creds):
    ssl = {"ca": RDS_CA_BUNDLE} if Path(RDS_CA_BUNDLE).exists() else None
    return pymysql.connect(
        host=DB_HOST, port=DB_PORT, user=creds["user"], password=creds["password"],
        database=DB_NAME, charset="utf8mb4", ssl=ssl, connect_timeout=5,
        cursorclass=pymysql.cursors.DictCursor, autocommit=True)


def get_db():
    """Open a connection. RDS rotates the managed password, so retry once with fresh credentials."""
    try:
        return _connect(_load_credentials())
    except pymysql.err.OperationalError as exc:
        if exc.args and exc.args[0] == 1045:  # access denied -> password may have rotated
            return _connect(_load_credentials(force=True))
        raise


def ensure_schema():
    global _schema_ready
    if _schema_ready:
        return
    sql = (BASE_DIR / "schema.sql").read_text()
    conn = get_db()
    try:
        with conn.cursor() as cur:
            for statement in filter(None, (s.strip() for s in sql.split(";"))):
                cur.execute(statement)
        _schema_ready = True
    finally:
        conn.close()


# ----------------------------------------------------------------------- assets
def asset_url(filename):
    """Pre-signed URL for a private S3 object; falls back to Flask's static folder locally."""
    if _s3:
        return _s3.generate_presigned_url(
            "get_object", Params={"Bucket": S3_BUCKET, "Key": f"static/{filename}"},
            ExpiresIn=900)
    return url_for("static", filename=filename)


@app.context_processor
def inject_helpers():
    return {"asset_url": asset_url, "instance_id": INSTANCE_ID, "az": AVAILABILITY_ZONE}


# ----------------------------------------------------------------------- routes
@app.get("/")
def index():
    messages, db_error = [], None
    try:
        ensure_schema()
        conn = get_db()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT name, message, served_by, created_at "
                            "FROM messages ORDER BY id DESC LIMIT 10")
                messages = cur.fetchall()
        finally:
            conn.close()
    except Exception:
        log.exception("database error")
        db_error = "The database is not reachable right now."
    return render_template("index.html", messages=messages, db_error=db_error,
                           status=request.args.get("status"))


@app.post("/messages")
def add_message():
    name = (request.form.get("name") or "").strip()[:80]
    message = (request.form.get("message") or "").strip()[:500]
    if not name or not message:
        return redirect(url_for("index", status="invalid"))
    try:
        ensure_schema()
        conn = get_db()
        try:
            with conn.cursor() as cur:
                cur.execute("INSERT INTO messages (name, message, served_by) VALUES (%s, %s, %s)",
                            (name, message, INSTANCE_ID))
        finally:
            conn.close()
    except Exception:
        log.exception("could not save message")
        return redirect(url_for("index", status="error"))
    return redirect(url_for("index", status="saved"))


@app.get("/api/messages")
def api_messages():
    ensure_schema()
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, name, message, served_by, created_at "
                        "FROM messages ORDER BY id DESC LIMIT 50")
            rows = cur.fetchall()
    finally:
        conn.close()
    for row in rows:
        row["created_at"] = row["created_at"].isoformat()
    return jsonify(rows)


@app.get("/health")
def health():
    """Load balancer health check: cheap, does not touch the database."""
    return jsonify(status="ok", instance=INSTANCE_ID, az=AVAILABILITY_ZONE)


@app.get("/health/db")
def health_db():
    """Deeper check used by humans and test scripts."""
    try:
        conn = get_db()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 AS ok")
                cur.fetchone()
        finally:
            conn.close()
        return jsonify(status="ok", database="reachable")
    except Exception:
        log.exception("database health check failed")
        return jsonify(status="error", database="unreachable"), 503


@app.get("/compute")
def compute():
    """CPU-bound endpoint used by scripts/load_test.sh to trigger auto scaling."""
    try:
        n = max(1, min(int(request.args.get("n", 50_000)), MAX_COMPUTE_N))
    except ValueError:
        n = 50_000
    count = 0
    for candidate in range(2, n):
        if all(candidate % d for d in range(2, int(candidate ** 0.5) + 1)):
            count += 1
    return jsonify(limit=n, primes_found=count, instance=INSTANCE_ID)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8000, debug=False)
