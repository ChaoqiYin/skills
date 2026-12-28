"""Bot-only Feishu operations used by the issue tracker."""

import http.client
import json
from pathlib import Path
import re
import secrets
import threading
import time
from urllib.parse import urlencode

import credentials
import record_query


class Failure(Exception):
    def __init__(self, message, kind="invalid_arguments", status=2):
        super().__init__(message)
        self.kind = kind
        self.status = status


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", value):
        raise Failure("Missing or invalid resource ID.")
    return value


def multipart(fields, filename, content):
    boundary = secrets.token_hex(20)
    parts = []
    for key, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                  f'filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode())
    parts.extend([content, f"\r\n--{boundary}--\r\n".encode()])
    return b"".join(parts), "multipart/form-data; boundary=" + boundary


class Client:
    def __init__(self, config, project):
        try:
            self.credentials = credentials.application(project, config)
        except (KeyError, TypeError, ValueError) as error:
            message = str(error) or "Invalid issueTracker.app configuration."
            raise Failure(message, "configuration") from None
        self.token = None
        self.expires = 0
        self.writing = False
        self.lock = threading.Lock()

    def ensure_token(self):
        with self.lock:
            if self.token and time.monotonic() < self.expires:
                return
            auth = self.send("POST", "/auth/v3/tenant_access_token/internal",
                             json.dumps(self.credentials).encode(), {"Content-Type": "application/json"})
            token = auth.get("tenant_access_token")
            if not isinstance(token, str) or not token.strip():
                raise Failure("Missing tenant token.", "authentication", 1)
            self.token = token
            self.expires = time.monotonic() + max(0, int(auth.get("expire", 0)) - 60)

    def send(self, method, path, body, headers):
        connection = http.client.HTTPSConnection("open.feishu.cn", timeout=90)
        try:
            connection.request(method, "/open-apis" + path, body, headers)
            response = connection.getresponse()
            if response.status == 429:
                raise Failure("Feishu rate limit.", "rate_limit", 1)
            if not 200 <= response.status < 300:
                raise Failure(f"Feishu HTTP {response.status}.", "http_error", 1)
            result = json.loads(response.read())
        except (OSError, http.client.HTTPException, ValueError):
            raise Failure("Unable to verify Feishu response.", "network_error", 1) from None
        finally:
            connection.close()
        if not isinstance(result, dict) or type(result.get("code")) is not int:
            raise Failure("Invalid Feishu response.", "api_error", 1)
        if result["code"]:
            raise Failure(f"Feishu error code {result['code']}.", "api_error", 1)
        return result

    def request(self, method, path, data=None, query=None, file=None, read=False):
        self.ensure_token()
        if query:
            path += "?" + urlencode(query, doseq=True)
        if file:
            body, mime = multipart(data, *file)
        else:
            body = None if data is None else json.dumps(data, allow_nan=False).encode()
            mime = "application/json"
        if method != "GET" and not read:
            self.writing = True
        result = self.send(method, path, body, {
            "Content-Type": mime, "Authorization": "Bearer " + self.token})
        if path == MEDIA + "upload_part" or method == "DELETE":
            return result.get("data", {})
        return result["data"]

    def record_attachments(self, base_token, table_id, record_id):
        base = identifier(base_token)
        table = identifier(table_id)
        record = identifier(record_id)
        data = self.request("POST", f"/base/v3/bases/{base}/tables/{table}/get_attachments",
                            {"record_id_list": [record]}, read=True)
        if not isinstance(data, dict):
            raise Failure("Invalid Feishu response.", "api_error", 1)
        return data

    def download(self, file_token, extra, stream):
        ident = identifier(file_token)
        self.ensure_token()
        path = MEDIA + ident + "/download"
        if extra is not None:
            path += "?" + urlencode({"extra": extra})
        connection = http.client.HTTPSConnection("open.feishu.cn", timeout=90)
        try:
            connection.request("GET", "/open-apis" + path, None,
                               {"Authorization": "Bearer " + self.token})
            response = connection.getresponse()
            if response.status == 429:
                raise Failure("Feishu rate limit.", "rate_limit", 1)
            if not 200 <= response.status < 300:
                raise Failure(f"Feishu HTTP {response.status}.", "http_error", 1)
            content_type = response.getheader("Content-Type") or ""
            disposition = response.getheader("Content-Disposition") or ""
            is_attachment = disposition.split(";", 1)[0].strip().lower() == "attachment"
            length_header = (response.getheader("Content-Length") or "").strip()
            transfer = (response.getheader("Transfer-Encoding") or "").lower()
            expected_length = int(length_header) if length_header.isascii() and length_header.isdigit() else None
            chunked = "chunked" in transfer
            total = 0
            while True:
                chunk = response.read(64 * 1024)
                if not chunk:
                    break
                stream.write(chunk)
                total += len(chunk)
            if expected_length is not None and not chunked and total != expected_length:
                raise Failure("Incomplete attachment download.", "size_mismatch", 1)
            return total, content_type, is_attachment
        except Failure:
            raise
        except (OSError, http.client.HTTPException):
            raise Failure("Unable to download Feishu file.", "network_error", 1) from None
        finally:
            connection.close()


MEDIA = "/drive/v1/medias/"
PART_THRESHOLD = 20 * 1024 * 1024


def upload(client, base, path):
    size = path.stat().st_size
    metadata = dict(file_name=path.name, parent_type="bitable_file", parent_node=base, size=size)
    with path.open("rb") as stream:
        if size <= PART_THRESHOLD:
            return client.request("POST", MEDIA + "upload_all", metadata,
                                  file=(path.name, stream.read(size)))["file_token"]
        plan = client.request("POST", MEDIA + "upload_prepare", metadata)
        block, count = plan["block_size"], plan["block_num"]
        if block <= 0 or count != (size + block - 1) // block:
            raise Failure("Invalid upload plan.", "api_error", 1)
        for seq in range(count):
            chunk = stream.read(block)
            if len(chunk) != min(block, size - seq * block):
                raise Failure("File changed during upload.")
            client.request("POST", MEDIA + "upload_part",
                           dict(upload_id=plan["upload_id"], seq=seq, size=len(chunk)),
                           file=(path.name, chunk))
        return client.request("POST", MEDIA + "upload_finish",
                              dict(upload_id=plan["upload_id"], block_num=count))["file_token"]


def append_files(client, base, table, record, field, files):
    paths = [Path(name) for name in files]
    if not 1 <= len(paths) <= 50 or any(
            not p.is_file() or not 0 < p.stat().st_size <= 2 ** 31
            or re.search(r'["\r\n]', p.name) for p in paths):
        raise Failure("Expected 1-50 nonempty files up to 2 GiB each.")
    info = client.request("GET", table + "/fields/" + field)
    if info.get("field", info).get("type") != "attachment":
        raise Failure("Expected an attachment field.")
    tokens = [{"file_token": identifier(upload(client, base, p))} for p in paths]
    return client.request("POST", table + "/append_attachments",
                          {"attachments": {record: {field: tokens}}})


def comments(client, op, args):
    token = identifier(args.get("doc") or args.get("token"))
    if args.get("type") not in ("base", "bitable"):
        raise Failure("Expected a bitable document.")
    root = "/drive/v1/files/" + token
    path = root + "/comments"
    query = {"file_type": "bitable"}
    if op in ("+list-replies", "+add-reply"):
        path += "/" + identifier(args["comment-id"]) + "/replies"
    if op in ("+list-comments", "+list-replies"):
        query["page_size"] = int(args.get("page-size", 50))
        if "page-token" in args:
            query["page_token"] = args["page-token"]
        status = args.get("solved-status", "false")
        if op == "+list-comments" and status != "all":
            if status not in ("true", "false"):
                raise Failure("Invalid solved status.")
            query["is_solved"] = status
        return client.request("GET", path, query=query)
    content = json.loads(args["content"])
    if not isinstance(content, list) or not content:
        raise Failure("Expected comment elements.")
    elements = []
    for item in content:
        if item["type"] == "mention_user":
            elements.append(dict(type="person", person=dict(user_id=identifier(item["mention_user"]))))
        elif item["type"] == "text" and isinstance(item["text"], str):
            elements.append(dict(type="text_run", text_run=dict(text=item["text"])))
        else:
            raise Failure("Unsupported comment element.")
    if op == "+add-reply":
        return client.request("POST", path, {"content": {"elements": elements}}, query)
    table, record, view = map(identifier, args["block-id"].split("!"))
    anchor = dict(block_id=table, base_record_id=record, base_view_id=view)
    return client.request("POST", root + "/new_comments",
                          dict(file_type="bitable", anchor=anchor, reply_elements=content))


OPTIONS = {
    "base": {
        "+wiki-get": "token", "+table-list": "offset limit", "+table-get": "",
        "+view-list": "offset limit", "+view-get": "view-id",
        "+view-get-hierarchy": "view-id",
        "+field-list": "offset limit", "+field-list-v1": "page-size page-token",
        "+field-get": "field-id", "+field-create": "json",
        "+field-update": "field-id json yes", "+field-delete": "field-id yes",
        "+record-list": "offset limit filter-json field-id", "+record-search": "json",
        "+record-get": "record-id", "+record-upsert": "record-id json",
        "+record-history-list": "record-id page-size max-version",
        "+record-upload-attachment": "record-id field-id file",
    },
    "drive": {
        "+list-comments": "token type solved-status page-size page-token",
        "+list-replies": "token type comment-id page-size page-token",
        "+add-comment": "doc type block-id content",
        "+add-reply": "token type comment-id content",
    },
    "contact": {"+user-get": "user-id"},
}


def execute(client, arguments):
    domain, op, *options = arguments
    if op not in OPTIONS[domain]:
        raise Failure("Unsupported application operation.")
    allowed = OPTIONS[domain][op].split()
    if domain == "base" and op != "+wiki-get":
        allowed.extend(["base-token", "table-id"])
    args = {}
    iterator = iter(options)
    repeatable = {"file"}
    if op == "+record-list":
        repeatable.add("field-id")
    for flag in iterator:
        key = flag[2:]
        if not flag.startswith("--") or key not in allowed or key in args and key not in repeatable:
            raise Failure("Unsupported or duplicate option.")
        value = True if key == "yes" else next(iterator, None)
        if not value or (isinstance(value, str) and value.startswith("--")):
            raise Failure("Missing option value.")
        if key in repeatable:
            args.setdefault(key, []).append(value)
        else:
            args[key] = value
    if domain == "drive":
        return comments(client, op, args)
    if domain == "contact":
        return client.request("GET", "/contact/v3/users/" + identifier(args["user-id"]),
                              query={"user_id_type": "open_id"})
    if op == "+wiki-get":
        return client.request("GET", "/wiki/v2/spaces/get_node", query={"token": identifier(args["token"])})
    base = identifier(args["base-token"])
    root = "/base/v3/bases/" + base
    tables = root + "/tables"
    table = tables if op == "+table-list" else tables + "/" + identifier(args["table-id"])
    if op == "+table-get":
        return client.request("GET", table)
    if op == "+view-get":
        return client.request("GET", table + "/views/" + identifier(args["view-id"]))
    if op == "+field-list-v1":
        try:
            page_size = int(args.get("page-size", 100))
        except ValueError:
            raise Failure("Invalid page size.") from None
        if not 1 <= page_size <= 500:
            raise Failure("Invalid page size.")
        query = {"page_size": page_size}
        if "page-token" in args:
            query["page_token"] = identifier(args["page-token"])
        return client.request(
            "GET", "/bitable/v1/apps/" + base + "/tables/"
            + identifier(args["table-id"]) + "/fields", query=query)
    if op == "+view-get-hierarchy":
        return client.request(
            "GET", "/bitable/v1/apps/" + base + "/tables/" + identifier(args["table-id"])
            + "/views/" + identifier(args["view-id"]))
    if op in ("+table-list", "+field-list", "+view-list", "+record-list"):
        suffix = {"+table-list": "", "+field-list": "/fields", "+view-list": "/views",
                  "+record-list": "/records"}[op]
        query = dict(offset=int(args.get("offset", 0)), limit=int(args.get("limit", 300 if op == "+field-list" else 100)))
        if "filter-json" in args:
            try:
                payload = record_query.parse_filter_json(args["filter-json"])
            except ValueError:
                raise Failure("Invalid filter JSON.") from None
            query["filter"] = record_query.serialize_filter(payload)
        if "field-id" in args:
            query["field_id"] = [identifier(value) for value in args["field-id"]]
        return client.request("GET", table + suffix, query=query)
    payload = json.loads(args["json"]) if "json" in args else None
    if "json" in allowed and not (isinstance(payload, dict) and payload):
        if op != "+field-create" or not isinstance(payload, list) or not payload:
            raise Failure("Expected a nonempty JSON object.")
    if op == "+field-create":
        fields = payload if isinstance(payload, list) else [payload]
        if not all(isinstance(f, dict) and f for f in fields):
            raise Failure("Invalid field definition.")
        return {"fields": [client.request("POST", table + "/fields", f) for f in fields]}
    if op.startswith("+field-"):
        path = table + "/fields/" + identifier(args["field-id"])
        if op == "+field-get":
            return client.request("GET", path)
        if not args.get("yes"):
            raise Failure("Explicit confirmation required.", "confirmation", 10)
        return client.request("PUT" if op == "+field-update" else "DELETE", path, payload)
    records = table + "/records"
    if op == "+record-search":
        return client.request("POST", records + "/search", payload, read=True)
    if op == "+record-upsert" and "record-id" not in args:
        return client.request("POST", records, payload)
    record = identifier(args["record-id"])
    if op == "+record-upsert":
        return client.request("PATCH", records + "/" + record, payload)
    if op == "+record-get":
        return client.request("POST", records + "/batch_get", {"record_id_list": [record]}, read=True)
    if op == "+record-history-list":
        query = dict(record_id=record, table_id=args["table-id"], page_size=int(args.get("page-size", 30)))
        if "max-version" in args:
            query["max_version"] = int(args["max-version"])
        return client.request("GET", root + "/record_history", query=query)
    return append_files(client, base, table, record, identifier(args["field-id"]), args["file"])
