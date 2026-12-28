#!/usr/bin/env python3
"""Read user attachment metadata and download selected files into a run cache."""

import argparse
import concurrent.futures
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import threading
import time
import unicodedata


SCRIPT = Path(__file__).resolve()
if str(SCRIPT.parent) not in sys.path:
    sys.path.insert(0, str(SCRIPT.parent))

import feishu_api
from feishu_api import Failure


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


resources = load_module("cleanup_resources", SCRIPT.parents[2] / "cleanup/scripts/resources.py")
handoff = load_module("bot_handoff", SCRIPT.parents[2] / "bot-mode/scripts/handoff.py")

FIELD = "userAttachments"
DELIVERY = "attachments"
IDENTIFIER = re.compile(r"[a-zA-Z0-9_-]+")
PARTIAL_PREFIX = ".partial-"
PARTIAL_NAME = re.compile(r"\.partial-[0-9a-f]{32}")
DEFAULT_CONCURRENCY = 2
MAX_CONCURRENCY = 3
MAX_ATTEMPTS = 3
RETRY_DELAYS = (0.5, 1.0)
MIN_INTERVAL = 0.2
ERROR_JSON_LIMIT = 64 * 1024
DOWNLOAD_DIR = ("cache", "user-attachments")


def identifier(value, name):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise Failure(f"Invalid {name}.", "invalid_arguments", 2)
    return value


def load_project(project):
    try:
        path = Path(project).resolve(strict=True) / ".bottack/config.json"
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        raise Failure("Cannot read project configuration.", "configuration", 2) from None
    tracker = config.get("issueTracker") if isinstance(config, dict) else None
    if (not isinstance(tracker, dict) or tracker.get("provider") != "lark-base"
            or tracker.get("identity") != "bot"):
        raise Failure("Expected an enabled bot issue tracker.", "configuration", 2)
    if not isinstance(tracker.get("app"), dict):
        raise Failure(
            "Missing issueTracker.app configuration. Set issueTracker.app and top-level envFile.",
            "configuration", 2)
    return config, tracker


def target(tracker):
    return (identifier(tracker.get("baseToken"), "base token"),
            identifier(tracker.get("tableId"), "table ID"))


def user_field(tracker):
    fields = tracker.get("fields")
    if not isinstance(fields, dict):
        raise Failure("Missing issueTracker.fields mapping.", "configuration", 2)
    field_id = fields.get(FIELD)
    if not isinstance(field_id, str) or not IDENTIFIER.fullmatch(field_id):
        raise Failure("Configure issueTracker.fields.userAttachments first.", "configuration", 2)
    if fields.get(DELIVERY) == field_id or any(
            key != FIELD and value == field_id for key, value in fields.items()):
        raise Failure("userAttachments must not reuse another configured field.", "configuration", 2)
    return field_id


def normalize_item(item):
    if not isinstance(item, dict):
        raise Failure("Invalid attachment metadata.", "api_error", 1)
    token = item.get("file_token", item.get("fileToken"))
    if not isinstance(token, str) or not IDENTIFIER.fullmatch(token):
        raise Failure("Invalid attachment file token.", "api_error", 1)
    name = item.get("name", item.get("file_name"))
    if not isinstance(name, str) or not name.strip():
        name = "file"
    if any(character in name for character in "\x00\r\n"):
        name = re.sub(r"[\x00-\x1f\x7f]+", " ", name).strip() or "file"
    size = item.get("size")
    if size is not None and (type(size) is not int or size < 0):
        raise Failure("Invalid attachment size.", "api_error", 1)
    extra = item.get("extra_info")
    if extra is not None and not isinstance(extra, (str, dict, list)):
        raise Failure("Invalid attachment metadata.", "api_error", 1)
    return dict(fileToken=token, name=name, size=size, extraInfo=extra)


def checked_items(items):
    result = []
    seen = set()
    for value in items:
        item = normalize_item(value)
        if item["fileToken"] in seen:
            raise Failure("Duplicate attachment file token in metadata.", "api_error", 1)
        seen.add(item["fileToken"])
        result.append(item)
    return result


def decode_attachments(data, record_id, field_id):
    if not isinstance(data, dict) or not isinstance(data.get("attachments"), dict):
        raise Failure("Invalid attachment metadata.", "api_error", 1)
    cells = data["attachments"].get(record_id)
    if cells is None:
        return []
    if not isinstance(cells, dict):
        raise Failure("Invalid attachment metadata.", "api_error", 1)
    raw = cells.get(field_id)
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise Failure("Invalid attachment metadata.", "api_error", 1)
    return checked_items(raw)


def metadata_direct(config, project, tracker, record_id):
    base, table = target(tracker)
    field_id = user_field(tracker)
    client = feishu_api.Client(config, project)
    data = client.record_attachments(base, table, record_id)
    return decode_attachments(data, record_id, field_id)


def metadata(config, project, tracker, record_id):
    record_id = identifier(record_id, "record ID")
    user_field(tracker)
    return metadata_direct(config, project, tracker, record_id)


class RateLimiter:
    def __init__(self, interval=MIN_INTERVAL, clock=None, sleep=None):
        self.interval = interval
        self.clock = clock or time.monotonic
        self.sleep = sleep or time.sleep
        self.lock = threading.Lock()
        self.next_time = 0.0

    def acquire(self):
        while True:
            with self.lock:
                now = self.clock()
                wait = self.next_time - now
                if wait <= 0:
                    self.next_time = now + self.interval
                    return
            self.sleep(wait)


def cache_filename(token, name):
    clean = unicodedata.normalize("NFC", name)
    clean = clean.replace("\\", "/").rsplit("/", 1)[-1]
    clean = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff._-]+", "_", clean)
    clean = clean.strip("._") or "file"
    if len(clean) > 80:
        stem, dot, ending = clean.rpartition(".")
        if dot and 0 < len(ending) <= 10:
            clean = stem[:max(1, 80 - len(ending) - 1)] + "." + ending
        else:
            clean = clean[:80]
    return token + "-" + clean


def binding_matches(value, base, table, record_id):
    return (isinstance(value, dict)
            and value.get("baseToken") == base
            and value.get("tableId") == table
            and value.get("recordId") == record_id)


def handoff_binding(project, tracker, task, base, table, record_id):
    project_path = Path(project).resolve()
    directory = tracker.get("handoffDirectory", ".bottack/handoffs")
    if (not isinstance(directory, str) or not directory.strip()
            or Path(directory).is_absolute() or "\0" in directory):
        return False
    folder = (project_path / directory).resolve()
    if project_path not in folder.parents or folder.is_symlink() or not folder.is_dir():
        return False
    try:
        children = list(folder.iterdir())
    except OSError:
        return False
    for path in children:
        if not re.fullmatch(r"blk_[0-9a-f]{24}\.json", path.name):
            continue
        try:
            if path.is_symlink() or not path.is_file():
                continue
            document = handoff.validate(handoff.load_json(path))
        except (OSError, ValueError, handoff.HandoffError):
            continue
        task_info = document.get("task", {})
        if (task_info.get("id") == task
                and (task_info.get("baseToken"), task_info.get("tableId"),
                     task_info.get("recordId")) == (base, table, record_id)):
            return True
    return False


def require_run(project, config, tracker, task, run_id, record_id):
    record_id = identifier(record_id, "record ID")
    base, table = target(tracker)
    expected = f"{base}/{table}/{record_id}"
    canonical = re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+", task or "")
    if task != expected and canonical:
        raise Failure("Task ID does not match the project table and record.", "configuration", 2)
    try:
        resources.task_key(task)
        if not isinstance(run_id, str) or not resources.RUN.fullmatch(run_id):
            raise ValueError("Invalid run ID")
        root = Path(project).resolve(strict=True) / ".bottack"
        resources.directory(root)
        runs = root / "resources"
        resources.directory(runs)
        run = runs / run_id
        resources.directory(run)
        record = resources.read(run)
        if record["task"] != task:
            raise ValueError("Run belongs to another task")
        if task != expected and not (
                binding_matches(record, base, table, record_id)
                or any(binding_matches(record.get(key), base, table, record_id)
                       for key in ("binding", "record", "taskBinding"))
                or handoff_binding(project, tracker, task, base, table, record_id)):
            raise ValueError("Historical task ID requires a verified record binding")
        cache = run / "cache"
        resources.directory(cache)
    except (OSError, ValueError) as error:
        raise Failure(f"Invalid run binding: {error}", "configuration", 2) from None
    return root, run, cache / DOWNLOAD_DIR[1]


@contextmanager
def cleanup_lock(root):
    lock = root / ".cleanup.lock"
    try:
        lock.mkdir(mode=0o700)
    except FileExistsError:
        raise Failure("Resource cleanup or another attachment download is in progress.",
                      "busy", 1) from None
    except OSError:
        raise Failure("Cannot lock project resources.", "busy", 1) from None
    try:
        yield
    finally:
        try:
            lock.rmdir()
        except OSError:
            pass


@contextmanager
def busy_run(run):
    marker = run / ".busy"
    try:
        marker.mkdir(mode=0o700)
    except FileExistsError:
        raise Failure("Run is busy.", "busy", 1) from None
    except OSError:
        raise Failure("Cannot mark run busy.", "busy", 1) from None
    try:
        yield
    finally:
        try:
            marker.rmdir()
        except OSError:
            pass


def prepare_cache(cache):
    if os.path.lexists(cache):
        try:
            resources.directory(cache)
        except (OSError, ValueError):
            raise Failure("Unsafe user attachment cache directory.", "configuration", 2) from None
        if cache.is_mount():
            raise Failure("Unsafe user attachment cache directory.", "configuration", 2)
    else:
        try:
            cache.mkdir(mode=0o700)
        except OSError:
            raise Failure("Cannot create user attachment cache directory.", "configuration", 2) from None
    for child in cache.iterdir():
        if not PARTIAL_NAME.fullmatch(child.name):
            continue
        try:
            info = child.lstat()
            if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                child.unlink()
        except OSError:
            pass


def relative_result(project, path):
    return path.relative_to(Path(project).resolve()).as_posix()


def extra_query(extra):
    if extra is None:
        return None
    if isinstance(extra, str):
        return extra
    return json.dumps(extra, ensure_ascii=False, separators=(",", ":"))


def publish(temp, final):
    if os.path.lexists(final):
        raise Failure("Attachment file already exists.", "conflict", 1)
    try:
        os.link(temp, final)
    except FileExistsError:
        raise Failure("Attachment file already exists.", "conflict", 1) from None
    except OSError:
        raise Failure("Cannot store attachment file.", "io_error", 1) from None
    try:
        os.unlink(temp)
    except OSError:
        pass


def temporary_path(cache):
    for unused in range(32):
        path = cache / (PARTIAL_PREFIX + secrets.token_hex(16))
        if not os.path.lexists(path):
            return path
    raise Failure("Cannot allocate temporary file.", "io_error", 1)


def json_error_response(path, content_type):
    if not isinstance(content_type, str):
        return None
    mime = content_type.split(";", 1)[0].strip().lower()
    if mime not in {"application/json", "text/json"}:
        return None
    try:
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_size > ERROR_JSON_LIMIT):
            return None
        value = json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None
    if not isinstance(value, dict):
        return None
    code = value.get("code")
    if (type(code) is int and code != 0
            and isinstance(value.get("msg", value.get("message")), str)):
        return "rate_limit" if code == 99991400 else "api_error"
    return None


def verify_download(temp, item, content_type, is_attachment=False):
    try:
        info = temp.lstat()
    except OSError:
        raise Failure("The download did not create the file.", "io_error", 1) from None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise Failure("The download produced an unsafe file.", "io_error", 1)
    expected = item["size"]
    if not is_attachment:
        error_kind = json_error_response(temp, content_type)
        if error_kind:
            message = ("Feishu rate limit." if error_kind == "rate_limit"
                       else "Download returned an error response.")
            raise Failure(message, error_kind, 1)
    if expected is not None and info.st_size == expected:
        return info.st_size
    if expected is not None:
        raise Failure("Attachment size mismatch.", "size_mismatch", 1)
    return info.st_size


def direct_download(client, cache, target_path, item):
    temp = temporary_path(cache)
    try:
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            written, content_type, is_attachment = client.download(
                item["fileToken"], extra_query(item["extraInfo"]), stream)
            stream.flush()
            os.fsync(stream.fileno())
        if temp.stat().st_size != written:
            raise Failure("Incomplete attachment download.", "size_mismatch", 1)
        size = verify_download(temp, item, content_type, is_attachment)
        publish(temp, target_path)
        return size
    except Failure:
        discard(temp)
        raise
    except OSError:
        discard(temp)
        raise Failure("Cannot store attachment file.", "io_error", 1) from None


def discard(path):
    try:
        if path.is_symlink() or path.is_file():
            path.unlink()
    except OSError:
        pass


def download_item(project, item, cache, target_path, client, limiter, sleeper):
    for attempt in range(MAX_ATTEMPTS):
        limiter.acquire()
        try:
            size = direct_download(client, cache, target_path, item)
            return dict(fileToken=item["fileToken"], name=item["name"],
                        path=relative_result(project, target_path), size=size, status="downloaded")
        except Failure as error:
            if error.kind in {"rate_limit", "size_mismatch"} and attempt + 1 < MAX_ATTEMPTS:
                sleeper(RETRY_DELAYS[min(attempt, len(RETRY_DELAYS) - 1)])
                continue
            return dict(fileToken=item["fileToken"], name=item["name"],
                        path=relative_result(project, target_path), size=None, status="failed",
                        error=dict(type=error.kind, message=str(error)))
        except Exception:
            return dict(fileToken=item["fileToken"], name=item["name"],
                        path=relative_result(project, target_path), size=None, status="failed",
                        error=dict(type="io_error", message="Attachment download failed."))


def download(config, project, tracker, record_id, task, run_id, file_tokens,
             source_comment_id=None, concurrency=DEFAULT_CONCURRENCY, limiter=None, sleeper=None):
    record_id = identifier(record_id, "record ID")
    user_field(tracker)
    if not isinstance(file_tokens, list) or not file_tokens:
        raise Failure("Select one or more explicit attachment file tokens.", "invalid_arguments", 2)
    tokens = [identifier(value, "attachment file token") for value in file_tokens]
    if len(set(tokens)) != len(tokens):
        raise Failure("Duplicate attachment file token in selection.", "invalid_arguments", 2)
    if source_comment_id is not None:
        source_comment_id = identifier(source_comment_id, "source comment ID")
    if type(concurrency) is not int or not 1 <= concurrency <= MAX_CONCURRENCY:
        raise Failure(f"Concurrency must be between 1 and {MAX_CONCURRENCY}.", "invalid_arguments", 2)
    sleeper = sleeper or time.sleep
    limiter = limiter or RateLimiter(sleep=sleeper)

    client = feishu_api.Client(config, project)
    root, run, cache = require_run(project, config, tracker, task, run_id, record_id)
    selected = metadata(config, project, tracker, record_id)
    for item in selected:
        item["recordId"] = record_id
    by_token = {item["fileToken"]: item for item in selected}
    missing = [token for token in tokens if token not in by_token]
    if missing:
        raise Failure("Selected files do not belong to the configured field and record.",
                      "invalid_arguments", 2)

    with cleanup_lock(root):
        root, run, cache = require_run(project, config, tracker, task, run_id, record_id)
        with busy_run(run):
            prepare_cache(cache)
            results = {}
            pending = []
            for token in tokens:
                item = by_token[token]
                name = cache_filename(token, item["name"])
                path = cache / name
                if path.parent != cache:
                    raise Failure("Unsafe attachment cache path.", "configuration", 2)
                if os.path.lexists(path):
                    try:
                        info = path.lstat()
                    except OSError:
                        info = None
                    if (info is None or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
                        results[token] = dict(
                            fileToken=token, name=item["name"],
                            path=relative_result(project, path), size=None, status="failed",
                            error=dict(type="conflict", message="Attachment path conflicts."))
                        continue
                    if item["size"] is not None and info.st_size != item["size"]:
                        discard(path)
                        if os.path.lexists(path):
                            results[token] = dict(
                                fileToken=token, name=item["name"],
                                path=relative_result(project, path), size=None, status="failed",
                                error=dict(type="conflict", message="Attachment path conflicts."))
                            continue
                        pending.append((token, item, path))
                        continue
                    results[token] = dict(
                        fileToken=token, name=item["name"],
                        path=relative_result(project, path), size=info.st_size, status="cached")
                    continue
                pending.append((token, item, path))
            if pending:
                workers = max(1, min(concurrency, len(pending)))
                with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                    futures = {
                        pool.submit(download_item, project, item, cache, path, client,
                                    limiter, sleeper): token
                        for token, item, path in pending
                    }
                    for future in concurrent.futures.as_completed(futures):
                        results[futures[future]] = future.result()
            files = [results[token] for token in tokens]
            succeeded = all(item["status"] != "failed" for item in files)
            return dict(
                ok=succeeded, recordId=record_id, fieldId=user_field(tracker), task=task,
                run=run.name, sourceCommentId=source_comment_id,
                directory=relative_result(project, cache), files=files)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    commands = parser.add_subparsers(dest="command", required=True)
    list_command = commands.add_parser("metadata", help="Read selected field metadata")
    list_command.add_argument("--record-id", required=True)
    list_command.add_argument("--field-id", help="Ignored; uses issueTracker.fields.userAttachments")
    get_command = commands.add_parser("download", help="Download explicit file tokens")
    get_command.add_argument("--record-id", required=True)
    get_command.add_argument("--task", required=True)
    get_command.add_argument("--run", required=True)
    get_command.add_argument("--file-token", action="append", required=True)
    get_command.add_argument("--source-comment-id")
    get_command.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY)
    args = parser.parse_args(argv)
    try:
        config, tracker = load_project(args.project)
        if args.command == "metadata":
            record_id = identifier(args.record_id, "record ID")
            field_id = user_field(tracker)
            if args.field_id is not None and args.field_id != field_id:
                raise Failure("Only issueTracker.fields.userAttachments can be read.",
                              "invalid_arguments", 2)
            items = metadata(config, args.project, tracker, record_id)
            data = dict(recordId=record_id, fieldId=field_id, files=[
                dict(fileToken=item["fileToken"], name=item["name"], size=item["size"])
                for item in items
            ])
            print(json.dumps(dict(ok=True, identity="bot", data=data), ensure_ascii=False))
            return 0
        data = download(
            config, args.project, tracker, args.record_id, args.task, args.run,
            args.file_token, source_comment_id=args.source_comment_id, concurrency=args.concurrency)
        print(json.dumps(dict(ok=data["ok"], identity="bot", data=data), ensure_ascii=False))
        return 0 if data["ok"] else 1
    except Failure as error:
        print(json.dumps(dict(ok=False, identity=None,
                              error=dict(type=error.kind, message=str(error))), ensure_ascii=False),
              file=sys.stderr)
        return error.status


if __name__ == "__main__":
    sys.exit(main())
