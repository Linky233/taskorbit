import json
import os
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import uuid
import webbrowser
from datetime import datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from flask import Flask, jsonify, render_template, request, send_from_directory

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
APP_NAME = "TaskOrbit"
ASSETS_DIR = os.path.join(BASE_DIR, "assets")
APP_ICON_FILE = os.path.join(ASSETS_DIR, "taskorbit-icon.png")
DATA_DIR = os.path.join(BASE_DIR, "data")
TASKS_FILE = os.path.join(DATA_DIR, "tasks.json")
LOGS_FILE = os.path.join(DATA_DIR, "logs.json")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
STARTUP_SHORTCUT = os.path.join(
    os.environ.get("APPDATA", ""),
    "Microsoft",
    "Windows",
    "Start Menu",
    "Programs",
    "Startup",
    f"{APP_NAME}.lnk",
)
DAY_ROLLOVER_HOUR = 4
RUN_TIMEOUT_SECONDS = 3600
LIVE_OUTPUT_LIMIT = 30000
PERSISTED_OUTPUT_LIMIT = 12000
FAILURE_STATUSES = {"failed", "error", "timeout"}
DONE_STATUSES = {"success", "failed", "error", "timeout", "stopped", "interrupted"}

running_tasks = {}
running_lock = threading.Lock()
logs_lock = threading.Lock()
scheduler = BackgroundScheduler()
scheduler_lock = threading.Lock()

DEFAULT_SCHEDULE = {
    "enabled": False,
    "mode": "daily",
    "time": "09:00",
    "weekdays": [],
}
WEEKDAY_CODES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

DEFAULT_SETTINGS = {
    "bark_url": "",
    "windows_notifications": True,
    "notify_on_success": True,
    "notify_on_failure": True,
    "autostart_enabled": False,
    "catch_up_missed_on_startup": True,
    "last_startup_catch_up_date": "",
}

TASK_TEMPLATES = [
    {
        "id": "python_script",
        "name": "Python script",
        "type": "python",
        "command": 'python "C:\\path\\to\\script.py"',
        "schedule": {"enabled": False, "mode": "daily", "time": "09:00", "weekdays": []},
    },
    {
        "id": "executable",
        "name": "Executable",
        "type": "executable",
        "command": '"C:\\path\\to\\program.exe"',
        "schedule": {"enabled": False, "mode": "daily", "time": "09:00", "weekdays": []},
    },
    {
        "id": "custom_daily",
        "name": "Custom daily task",
        "type": "custom",
        "command": "",
        "schedule": {"enabled": True, "mode": "daily", "time": "09:00", "weekdays": []},
    },
]

DEFAULT_TASKS = []


def ensure_data_files():
    os.makedirs(DATA_DIR, exist_ok=True)
    if not os.path.exists(TASKS_FILE):
        with open(TASKS_FILE, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_TASKS, f, ensure_ascii=False, indent=2)
    if not os.path.exists(LOGS_FILE):
        with open(LOGS_FILE, "w", encoding="utf-8") as f:
            json.dump([], f)
    if not os.path.exists(SETTINGS_FILE):
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_SETTINGS, f, ensure_ascii=False, indent=2)


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def powershell_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def is_autostart_enabled():
    return bool(STARTUP_SHORTCUT) and os.path.exists(STARTUP_SHORTCUT)


def set_autostart_enabled(enabled):
    if not STARTUP_SHORTCUT:
        return False

    if not enabled:
        if os.path.exists(STARTUP_SHORTCUT):
            os.remove(STARTUP_SHORTCUT)
        return False

    os.makedirs(os.path.dirname(STARTUP_SHORTCUT), exist_ok=True)
    launcher = os.path.join(BASE_DIR, "launch_hidden.vbs")
    icon = os.path.join(ASSETS_DIR, "taskorbit-icon.ico")
    script = "\n".join(
        [
            "$shell = New-Object -ComObject WScript.Shell",
            f"$shortcut = $shell.CreateShortcut({powershell_quote(STARTUP_SHORTCUT)})",
            "$shortcut.TargetPath = 'wscript.exe'",
            f"$shortcut.Arguments = '\"' + {powershell_quote(launcher)} + '\"'",
            f"$shortcut.WorkingDirectory = {powershell_quote(BASE_DIR)}",
            f"$shortcut.IconLocation = {powershell_quote(icon)}",
            "$shortcut.Save()",
        ]
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        check=True,
        capture_output=True,
        text=True,
    )
    return is_autostart_enabled()


def load_logs():
    with logs_lock:
        return load_json(LOGS_FILE)


def save_logs(logs):
    with logs_lock:
        save_json(LOGS_FILE, logs)


def append_log(log_entry):
    with logs_lock:
        logs = load_json(LOGS_FILE)
        logs.append(log_entry)
        save_json(LOGS_FILE, logs)


def update_log(log_id, **changes):
    with logs_lock:
        logs = load_json(LOGS_FILE)
        for log in logs:
            if log.get("id") == log_id:
                log.update(changes)
                break
        save_json(LOGS_FILE, logs)


def normalize_settings(settings):
    if not isinstance(settings, dict):
        settings = {}
    normalized = DEFAULT_SETTINGS.copy()
    normalized.update({key: settings.get(key, normalized[key]) for key in normalized})
    normalized["bark_url"] = str(normalized.get("bark_url") or "").strip()
    normalized["windows_notifications"] = bool(normalized.get("windows_notifications"))
    normalized["notify_on_success"] = bool(normalized.get("notify_on_success"))
    normalized["notify_on_failure"] = bool(normalized.get("notify_on_failure"))
    normalized["autostart_enabled"] = bool(normalized.get("autostart_enabled"))
    normalized["catch_up_missed_on_startup"] = bool(normalized.get("catch_up_missed_on_startup"))
    normalized["last_startup_catch_up_date"] = str(normalized.get("last_startup_catch_up_date") or "")
    return normalized


def load_settings():
    if not os.path.exists(SETTINGS_FILE):
        ensure_data_files()
    settings = normalize_settings(load_json(SETTINGS_FILE))
    settings["autostart_enabled"] = is_autostart_enabled()
    return settings


def save_settings(settings, apply_autostart=False):
    current = load_settings()
    current.update(settings or {})
    settings = normalize_settings(current)
    if apply_autostart:
        settings["autostart_enabled"] = set_autostart_enabled(settings["autostart_enabled"])
    save_json(SETTINGS_FILE, settings)
    return settings


def business_date(moment=None):
    moment = moment or datetime.now()
    return (moment - timedelta(hours=DAY_ROLLOVER_HOUR)).date()


def business_date_str(moment=None):
    return business_date(moment).strftime("%Y-%m-%d")


def normalize_schedule(schedule):
    if not isinstance(schedule, dict):
        schedule = {}

    normalized = DEFAULT_SCHEDULE.copy()
    normalized.update({k: schedule.get(k, normalized[k]) for k in normalized})
    normalized["enabled"] = bool(normalized.get("enabled"))
    normalized["mode"] = normalized.get("mode") if normalized.get("mode") in {"daily", "weekly"} else "daily"

    time_value = str(normalized.get("time") or "09:00").strip()
    try:
        hour, minute = [int(part) for part in time_value.split(":", 1)]
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError
        normalized["time"] = f"{hour:02d}:{minute:02d}"
    except Exception:
        normalized["time"] = DEFAULT_SCHEDULE["time"]

    weekdays = normalized.get("weekdays") or []
    if not isinstance(weekdays, list):
        weekdays = []
    normalized["weekdays"] = [day for day in weekdays if day in WEEKDAY_CODES]
    return normalized


def normalize_task(task):
    task["schedule"] = normalize_schedule(task.get("schedule"))
    return task


def migrate_tasks():
    tasks = [normalize_task(task) for task in load_json(TASKS_FILE)]
    save_json(TASKS_FILE, tasks)
    return tasks


def repair_interrupted_logs():
    logs = load_logs()
    changed = False
    now = datetime.now().isoformat()
    for log in logs:
        if log.get("status") == "running" and not log.get("end_time"):
            log["status"] = "interrupted"
            log["end_time"] = now
            log["output"] = ((log.get("output") or "").rstrip() + "\n程序重启，任务状态已标记为中断。").strip()
            changed = True
    if changed:
        save_logs(logs)


def build_schedule_trigger(schedule):
    schedule = normalize_schedule(schedule)
    if not schedule["enabled"]:
        return None

    hour, minute = [int(part) for part in schedule["time"].split(":")]
    if schedule["mode"] == "weekly":
        weekdays = schedule["weekdays"] or WEEKDAY_CODES
        return CronTrigger(day_of_week=",".join(weekdays), hour=hour, minute=minute)

    return CronTrigger(hour=hour, minute=minute)


def schedule_matches_date(schedule, target_date=None):
    schedule = normalize_schedule(schedule)
    if not schedule["enabled"]:
        return False

    target_date = target_date or business_date()
    if schedule["mode"] != "weekly":
        return True

    weekday = WEEKDAY_CODES[target_date.weekday()]
    weekdays = schedule["weekdays"] or WEEKDAY_CODES
    return weekday in weekdays


def task_has_success_today(task_id, target_date=None):
    target_date = target_date or business_date()
    date_str = target_date.strftime("%Y-%m-%d")
    logs = load_logs()
    return any(
        log.get("task_id") == task_id
        and log.get("date") == date_str
        and log.get("status") == "success"
        for log in logs
    )


def task_should_run_today(task, target_date=None):
    target_date = target_date or business_date()
    schedule = normalize_schedule(task.get("schedule"))
    return schedule_matches_date(schedule, target_date) and not task_has_success_today(task["id"], target_date)


def schedule_job_id(task_id):
    return f"taskorbit_{task_id}"


def configure_task_schedule(task):
    schedule = normalize_schedule(task.get("schedule"))
    job_id = schedule_job_id(task["id"])

    with scheduler_lock:
        if scheduler.get_job(job_id):
            scheduler.remove_job(job_id)

        trigger = build_schedule_trigger(schedule)
        if trigger:
            scheduler.add_job(
                run_scheduled_task,
                trigger,
                args=[task["id"]],
                id=job_id,
                replace_existing=True,
                coalesce=True,
                max_instances=1,
                misfire_grace_time=300,
            )


def configure_scheduler():
    tasks = migrate_tasks()
    with scheduler_lock:
        scheduler.remove_all_jobs()
    for task in tasks:
        configure_task_schedule(task)
    if not scheduler.running:
        scheduler.start()


def get_next_run_time(task_id):
    with scheduler_lock:
        job = scheduler.get_job(schedule_job_id(task_id))
        if not job or not job.next_run_time:
            return None
        return job.next_run_time


def task_should_catch_up_now(task):
    if not task_should_run_today(task):
        return False

    next_run = get_next_run_time(task["id"])
    if not next_run:
        return False

    now = datetime.now(next_run.tzinfo) if next_run.tzinfo else datetime.now()
    return next_run.date() > now.date()


def run_startup_catch_up():
    settings = load_settings()
    today = business_date_str()
    if not settings.get("catch_up_missed_on_startup"):
        return
    if settings.get("last_startup_catch_up_date") == today:
        return

    settings["last_startup_catch_up_date"] = today
    save_settings(settings)

    tasks = [normalize_task(task) for task in load_json(TASKS_FILE)]
    for task in tasks:
        if task_should_catch_up_now(task):
            start_task(task)


def infer_command_cwd(command):
    cmd_path = command.strip().strip('"').split('"')[0]
    if os.path.exists(cmd_path):
        return os.path.dirname(cmd_path)

    if " " in command:
        parts = command.split()
        for part in parts[1:]:
            part = part.strip('"')
            if os.path.exists(part):
                return os.path.dirname(part)

    return None


def stop_process_tree(process):
    if not process or process.poll() is not None:
        return

    if os.name == "nt":
        result = subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            return

    try:
        process.terminate()
    except Exception:
        pass


def trim_output(text, limit):
    if len(text) <= limit:
        return text
    return text[-limit:]


def get_running_snapshot(task_id):
    with running_lock:
        task_info = running_tasks.get(task_id)
        if not task_info:
            return None
        return {
            "id": task_info["log_id"],
            "task_id": task_id,
            "task_name": task_info["task_name"],
            "date": task_info["date"],
            "start_time": task_info["start_time"],
            "end_time": None,
            "status": "running",
            "output": task_info["output"],
            "updated_at": task_info["updated_at"],
        }


def append_live_output(task_id, chunk):
    if not chunk:
        return
    with running_lock:
        task_info = running_tasks.get(task_id)
        if not task_info:
            return
        task_info["output"] = trim_output(task_info.get("output", "") + chunk, LIVE_OUTPUT_LIMIT)
        task_info["updated_at"] = datetime.now().isoformat()


def stream_reader(stream, task_id, label=None):
    header_written = False
    try:
        for line in iter(stream.readline, ""):
            if label and not header_written:
                append_live_output(task_id, f"\n[{label}]\n")
                header_written = True
            append_live_output(task_id, line)
    finally:
        try:
            stream.close()
        except Exception:
            pass


def finalize_output(task_id, prefix=""):
    with running_lock:
        task_info = running_tasks.get(task_id)
        output = task_info.get("output", "") if task_info else ""
    output = (prefix + output).strip()
    return trim_output(output, PERSISTED_OUTPUT_LIMIT)


def latest_logs_by_task(logs):
    ordered = sorted(logs, key=lambda log: log.get("end_time") or log.get("start_time") or "", reverse=True)
    result = {}
    for log in ordered:
        task_id = log.get("task_id")
        if task_id and task_id not in result:
            result[task_id] = log
    return result


def consecutive_failure_count(logs, task_id):
    task_logs = sorted(
        [log for log in logs if log.get("task_id") == task_id],
        key=lambda log: log.get("end_time") or log.get("start_time") or "",
        reverse=True,
    )
    count = 0
    for log in task_logs:
        status = log.get("status")
        if status in FAILURE_STATUSES:
            count += 1
            continue
        if status == "running":
            continue
        break
    return count


def today_overview(tasks=None, logs=None):
    tasks = tasks or [normalize_task(task) for task in load_json(TASKS_FILE)]
    logs = logs or load_logs()
    today = business_date_str()
    today_logs = [log for log in logs if log.get("date") == today]
    latest_today = latest_logs_by_task(today_logs)
    daily_tasks = [task for task in tasks if schedule_matches_date(task.get("schedule"))]

    completed = 0
    failed = 0
    running = 0
    pending = 0
    items = []
    for task in daily_tasks:
        running_log = get_running_snapshot(task["id"])
        latest = running_log or latest_today.get(task["id"])
        status = latest.get("status") if latest else "pending"
        if status == "running":
            running += 1
        elif status == "success":
            completed += 1
        elif status in FAILURE_STATUSES:
            failed += 1
        else:
            pending += 1
        items.append({"task_id": task["id"], "task_name": task["name"], "status": status, "log": latest})

    return {
        "date": today,
        "total": len(daily_tasks),
        "completed": completed,
        "failed": failed,
        "running": running,
        "pending": pending,
        "items": items,
    }


def enrich_tasks(tasks):
    logs = load_logs()
    latest_map = latest_logs_by_task(logs)

    for task in tasks:
        running_log = get_running_snapshot(task["id"])
        latest_log = running_log or latest_map.get(task["id"])
        task["running"] = running_log is not None
        task["next_run_time"] = (get_next_run_time(task["id"]).isoformat() if get_next_run_time(task["id"]) else None)
        task["latest_log"] = latest_log
        task["failure_streak"] = consecutive_failure_count(logs, task["id"])
    return tasks


def should_notify(status):
    settings = load_settings()
    if status == "success":
        return settings["notify_on_success"]
    if status in FAILURE_STATUSES:
        return settings["notify_on_failure"]
    return False


def send_bark_notification(title, body):
    settings = load_settings()
    bark_url = settings.get("bark_url")
    if not bark_url:
        return

    base_url = bark_url.rstrip("/")
    if "/push" in base_url or base_url.endswith(".json"):
        data = urllib.parse.urlencode({"title": title, "body": body}).encode("utf-8")
        urllib.request.urlopen(base_url, data=data, timeout=5).read()
        return

    url = f"{base_url}/{urllib.parse.quote(title)}/{urllib.parse.quote(body)}"
    urllib.request.urlopen(url, timeout=5).read()


def send_windows_notification(title, body):
    settings = load_settings()
    if not settings.get("windows_notifications"):
        return
    try:
        from winotify import Notification

        toast = Notification(app_id=APP_NAME, title=title, msg=body)
        toast.show()
    except Exception:
        pass


def notify_task_finished(task_name, status):
    if not should_notify(status):
        return
    status_text = {
        "success": "成功",
        "failed": "失败",
        "error": "出错",
        "timeout": "超时",
    }.get(status, status)
    title = f"{APP_NAME}: {task_name}"
    body = f"运行{status_text}"
    threading.Thread(target=send_windows_notification, args=(title, body), daemon=True).start()
    threading.Thread(target=send_bark_notification, args=(title, body), daemon=True).start()


def run_task_thread(task_id, task_name, command):
    start_time = datetime.now()
    log_entry = {
        "id": str(uuid.uuid4()),
        "task_id": task_id,
        "task_name": task_name,
        "date": business_date_str(start_time),
        "start_time": start_time.isoformat(),
        "end_time": None,
        "status": "running",
        "output": "",
    }
    append_log(log_entry)

    with running_lock:
        running_tasks[task_id] = {
            "log_id": log_entry["id"],
            "task_name": task_name,
            "date": log_entry["date"],
            "start_time": log_entry["start_time"],
            "process": None,
            "stop_requested": False,
            "output": "",
            "updated_at": start_time.isoformat(),
        }

    process = None
    stdout_reader = None
    stderr_reader = None
    status = "error"
    end_time = datetime.now()

    try:
        cwd = infer_command_cwd(command)
        popen_kwargs = {}
        if os.name == "nt":
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True

        process = subprocess.Popen(
            command,
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            cwd=cwd or None,
            **popen_kwargs,
        )

        with running_lock:
            if task_id in running_tasks:
                running_tasks[task_id]["process"] = process
                stop_requested = running_tasks[task_id]["stop_requested"]
            else:
                stop_requested = False

        stdout_reader = threading.Thread(target=stream_reader, args=(process.stdout, task_id), daemon=True)
        stderr_reader = threading.Thread(
            target=stream_reader,
            args=(process.stderr, task_id, "STDERR"),
            daemon=True,
        )
        stdout_reader.start()
        stderr_reader.start()

        if stop_requested:
            stop_process_tree(process)

        deadline = time.time() + RUN_TIMEOUT_SECONDS
        while True:
            with running_lock:
                stop_requested = running_tasks.get(task_id, {}).get("stop_requested", False)

            if stop_requested and process.poll() is None:
                stop_process_tree(process)

            if process.poll() is not None:
                break

            if time.time() >= deadline:
                raise subprocess.TimeoutExpired(command, RUN_TIMEOUT_SECONDS)

            time.sleep(0.2)

        if stdout_reader:
            stdout_reader.join(timeout=2)
        if stderr_reader:
            stderr_reader.join(timeout=2)

        end_time = datetime.now()
        with running_lock:
            stop_requested = running_tasks.get(task_id, {}).get("stop_requested", False)

        if stop_requested:
            status = "stopped"
            output = finalize_output(task_id, "任务已手动停止。\n")
        else:
            status = "success" if process.returncode == 0 else "failed"
            output = finalize_output(task_id)
    except subprocess.TimeoutExpired:
        if process:
            stop_process_tree(process)
        end_time = datetime.now()
        status = "timeout"
        output = finalize_output(task_id, "任务超时（1 小时）。\n")
    except Exception as exc:
        end_time = datetime.now()
        status = "error"
        output = trim_output(str(exc), PERSISTED_OUTPUT_LIMIT)

    update_log(
        log_entry["id"],
        end_time=end_time.isoformat(),
        status=status,
        output=output,
    )
    notify_task_finished(task_name, status)

    with running_lock:
        running_tasks.pop(task_id, None)


def start_task(task):
    with running_lock:
        if task["id"] in running_tasks:
            return False

    thread = threading.Thread(
        target=run_task_thread,
        args=(task["id"], task["name"], task["command"]),
        daemon=True,
    )
    thread.start()
    return True


def run_scheduled_task(task_id):
    tasks = load_json(TASKS_FILE)
    task = next((normalize_task(task) for task in tasks if task["id"] == task_id), None)
    if not task or not task_should_run_today(task):
        return
    start_task(task)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/assets/<path:filename>")
def assets(filename):
    return send_from_directory(ASSETS_DIR, filename)


@app.route("/api/tasks", methods=["GET"])
def get_tasks():
    tasks = [normalize_task(task) for task in load_json(TASKS_FILE)]
    return jsonify(enrich_tasks(tasks))


@app.route("/api/task-templates", methods=["GET"])
def get_task_templates():
    return jsonify(TASK_TEMPLATES)


@app.route("/api/settings", methods=["GET"])
def get_settings():
    return jsonify(load_settings())


@app.route("/api/settings", methods=["PUT"])
def update_settings():
    try:
        return jsonify(save_settings(request.json or {}, apply_autostart=True))
    except Exception as exc:
        return jsonify({"error": f"保存设置失败：{exc}"}), 500


@app.route("/api/today", methods=["GET"])
def get_today():
    tasks = [normalize_task(task) for task in load_json(TASKS_FILE)]
    return jsonify(today_overview(tasks))


@app.route("/api/tasks/run-dailies", methods=["POST"])
def run_daily_tasks():
    tasks = [normalize_task(task) for task in load_json(TASKS_FILE)]
    started = []
    skipped = []
    for task in tasks:
        if not schedule_matches_date(task.get("schedule")):
            skipped.append({"id": task["id"], "name": task["name"], "reason": "not_daily_today"})
            continue
        if task_has_success_today(task["id"]):
            skipped.append({"id": task["id"], "name": task["name"], "reason": "already_success"})
            continue
        if start_task(task):
            started.append({"id": task["id"], "name": task["name"]})
        else:
            skipped.append({"id": task["id"], "name": task["name"], "reason": "running"})
    return jsonify({"ok": True, "started": started, "skipped": skipped})


@app.route("/api/tasks", methods=["POST"])
def add_task():
    data = request.json or {}
    name = data.get("name", "").strip()
    command = data.get("command", "").strip()
    task_type = data.get("type", "custom")
    schedule = normalize_schedule(data.get("schedule"))

    if not name or not command:
        return jsonify({"error": "名称和命令不能为空"}), 400

    tasks = load_json(TASKS_FILE)
    new_task = {
        "id": "task_" + str(uuid.uuid4())[:8],
        "name": name,
        "command": command,
        "type": task_type,
        "created_at": datetime.now().strftime("%Y-%m-%d"),
        "schedule": schedule,
    }
    tasks.append(new_task)
    save_json(TASKS_FILE, tasks)
    configure_task_schedule(new_task)
    return jsonify(new_task), 201


@app.route("/api/tasks/<task_id>", methods=["DELETE"])
def delete_task(task_id):
    tasks = load_json(TASKS_FILE)
    tasks = [task for task in tasks if task["id"] != task_id]
    save_json(TASKS_FILE, tasks)
    with scheduler_lock:
        job = scheduler.get_job(schedule_job_id(task_id))
        if job:
            scheduler.remove_job(schedule_job_id(task_id))
    return jsonify({"ok": True})


@app.route("/api/tasks/<task_id>", methods=["PUT"])
def update_task(task_id):
    with running_lock:
        is_running = task_id in running_tasks
    if is_running:
        return jsonify({"error": "任务正在运行，请结束后再修改"}), 409

    data = request.json or {}
    name = data.get("name", "").strip()
    command = data.get("command", "").strip()
    schedule = normalize_schedule(data.get("schedule"))

    if not name or not command:
        return jsonify({"error": "名称和命令不能为空"}), 400

    tasks = load_json(TASKS_FILE)
    task = next((item for item in tasks if item["id"] == task_id), None)
    if not task:
        return jsonify({"error": "任务不存在"}), 404

    task["name"] = name
    task["command"] = command
    task["schedule"] = schedule
    save_json(TASKS_FILE, tasks)
    configure_task_schedule(task)
    return jsonify(task)


@app.route("/api/tasks/<task_id>/run", methods=["POST"])
def run_task(task_id):
    with running_lock:
        is_running = task_id in running_tasks
    if is_running:
        return jsonify({"error": "任务正在运行中"}), 409

    tasks = load_json(TASKS_FILE)
    task = next((item for item in tasks if item["id"] == task_id), None)
    if not task:
        return jsonify({"error": "任务不存在"}), 404

    start_task(task)
    return jsonify({"ok": True, "message": f"任务 {task['name']} 已开始运行"})


@app.route("/api/tasks/<task_id>/stop", methods=["POST"])
def stop_task(task_id):
    with running_lock:
        task_info = running_tasks.get(task_id)
        if not task_info:
            return jsonify({"error": "任务没有在运行"}), 409

        task_info["stop_requested"] = True
        process = task_info.get("process")

    if process and process.poll() is None:
        stop_process_tree(process)

    return jsonify({"ok": True, "message": "已发送停止请求"})


@app.route("/api/logs", methods=["GET"])
def get_logs():
    month = request.args.get("month")
    logs = load_logs()
    if month:
        logs = [log for log in logs if log["date"].startswith(month)]
    return jsonify(logs)


@app.route("/api/status/<task_id>", methods=["GET"])
def get_task_status(task_id):
    running_log = get_running_snapshot(task_id)
    if running_log:
        return jsonify({"running": True, "log": running_log})

    logs = load_logs()
    latest_log = latest_logs_by_task(logs).get(task_id)
    return jsonify({"running": False, "log": latest_log})


if __name__ == "__main__":
    ensure_data_files()
    repair_interrupted_logs()
    configure_scheduler()
    run_startup_catch_up()

    def run_flask():
        app.run(host="127.0.0.1", port=5000, debug=False)

    flask_thread = threading.Thread(target=run_flask, daemon=True)
    flask_thread.start()

    webbrowser.open("http://localhost:5000")

    import pystray
    from PIL import Image, ImageDraw

    if os.path.exists(APP_ICON_FILE):
        icon_image = Image.open(APP_ICON_FILE).convert("RGBA")
    else:
        icon_image = Image.new("RGB", (32, 32), "#2563eb")
        draw = ImageDraw.Draw(icon_image)
        draw.text((8, 4), "T", fill="white")

    def on_open():
        webbrowser.open("http://localhost:5000")

    def on_exit():
        if scheduler.running:
            scheduler.shutdown(wait=False)
        os._exit(0)

    tray_icon = pystray.Icon(
        "taskorbit",
        icon_image,
        APP_NAME,
        menu=pystray.Menu(
            pystray.MenuItem("打开面板", on_open, default=True),
            pystray.MenuItem("退出", on_exit),
        ),
    )

    tray_icon.run()
