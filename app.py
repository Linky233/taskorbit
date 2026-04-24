import json
import os
import subprocess
import threading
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
DAY_ROLLOVER_HOUR = 4

running_tasks = {}
running_lock = threading.Lock()
scheduler = BackgroundScheduler()
scheduler_lock = threading.Lock()

DEFAULT_SCHEDULE = {
    "enabled": False,
    "mode": "daily",
    "time": "09:00",
    "weekdays": [],
}
WEEKDAY_CODES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

DEFAULT_TASKS = [
    {
        "id": "task_mihoyo",
        "name": "米游社签到",
        "command": 'python "D:\\programs\\MihoyoBBSTools-master\\main.py"',
        "type": "python",
        "created_at": datetime.now().strftime("%Y-%m-%d"),
    },
    {
        "id": "task_maa",
        "name": "MAA 自动化",
        "command": '"D:\\Games\\MAA-v5.23.1-win-x64\\MAA.exe"',
        "type": "executable",
        "created_at": datetime.now().strftime("%Y-%m-%d"),
    },
]


def ensure_data_files():
    os.makedirs(DATA_DIR, exist_ok=True)
    if not os.path.exists(TASKS_FILE):
        with open(TASKS_FILE, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_TASKS, f, ensure_ascii=False, indent=2)
    if not os.path.exists(LOGS_FILE):
        with open(LOGS_FILE, "w", encoding="utf-8") as f:
            json.dump([], f)


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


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
    logs = load_json(LOGS_FILE)
    changed = False
    now = datetime.now().isoformat()
    for log in logs:
        if log.get("status") == "running" and not log.get("end_time"):
            log["status"] = "interrupted"
            log["end_time"] = now
            log["output"] = (log.get("output") or "") + "\n程序重启，任务状态已标记为中断。"
            changed = True
    if changed:
        save_json(LOGS_FILE, logs)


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
    logs = load_json(LOGS_FILE)
    return any(
        log.get("task_id") == task_id
        and log.get("date") == date_str
        and log.get("status") == "success"
        for log in logs
    )


def task_should_run_today(task, target_date=None):
    target_date = target_date or business_date()
    schedule = normalize_schedule(task.get("schedule"))
    return (
        schedule_matches_date(schedule, target_date)
        and not task_has_success_today(task["id"], target_date)
    )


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


def run_startup_catch_up():
    tasks = [normalize_task(task) for task in load_json(TASKS_FILE)]
    for task in tasks:
        if task_should_run_today(task):
            start_task(task)


def get_next_run_time(task_id):
    job = scheduler.get_job(schedule_job_id(task_id))
    if not job or not job.next_run_time:
        return None
    return job.next_run_time.isoformat()


def infer_command_cwd(command):
    cmd_path = command.strip().strip('"').split('"')[0]
    if os.path.exists(cmd_path):
        return os.path.dirname(cmd_path)

    if " " in command:
        parts = command.split()
        for p in parts[1:]:
            p = p.strip('"')
            if os.path.exists(p):
                return os.path.dirname(p)

    return None


def collect_output(stdout, stderr):
    output = stdout[-2000:] if stdout else ""
    if stderr:
        output += "\n[STDERR]\n" + stderr[-1000:]
    return output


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

    logs = load_json(LOGS_FILE)
    logs.append(log_entry)
    save_json(LOGS_FILE, logs)

    with running_lock:
        running_tasks[task_id] = {
            "log_id": log_entry["id"],
            "process": None,
            "stop_requested": False,
        }

    process = None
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
            cwd=cwd or None,
            **popen_kwargs,
        )

        with running_lock:
            if task_id in running_tasks:
                running_tasks[task_id]["process"] = process
                stop_requested = running_tasks[task_id]["stop_requested"]
            else:
                stop_requested = False

        if stop_requested:
            stop_process_tree(process)

        stdout, stderr = process.communicate(timeout=3600)
        end_time = datetime.now()
        with running_lock:
            stop_requested = running_tasks.get(task_id, {}).get("stop_requested", False)

        if stop_requested:
            status = "stopped"
        else:
            status = "success" if process.returncode == 0 else "failed"

        output = collect_output(stdout, stderr)
        if status == "stopped":
            output = "任务已手动停止。\n" + output
    except subprocess.TimeoutExpired:
        stop_process_tree(process)
        try:
            stdout, stderr = process.communicate(timeout=5)
        except Exception:
            stdout, stderr = "", ""
        end_time = datetime.now()
        status = "timeout"
        output = "任务超时（1小时）\n" + collect_output(stdout, stderr)
    except Exception as e:
        end_time = datetime.now()
        status = "error"
        output = str(e)

    logs = load_json(LOGS_FILE)
    for log in logs:
        if log["id"] == log_entry["id"]:
            log["end_time"] = end_time.isoformat()
            log["status"] = status
            log["output"] = output
            break
    save_json(LOGS_FILE, logs)
    with running_lock:
        running_tasks.pop(task_id, None)


def start_task(task):
    with running_lock:
        if task["id"] in running_tasks:
            return False

    thread = threading.Thread(
        target=run_task_thread, args=(task["id"], task["name"], task["command"])
    )
    thread.daemon = True
    thread.start()
    return True


def run_scheduled_task(task_id):
    tasks = load_json(TASKS_FILE)
    task = next((normalize_task(t) for t in tasks if t["id"] == task_id), None)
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
    with running_lock:
        running_ids = set(running_tasks.keys())
    for task in tasks:
        task["running"] = task["id"] in running_ids
        task["next_run_time"] = get_next_run_time(task["id"])
    return jsonify(tasks)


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
    tasks = [t for t in tasks if t["id"] != task_id]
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
        return jsonify({"error": "任务运行中，结束后再修改"}), 409

    data = request.json or {}
    name = data.get("name", "").strip()
    command = data.get("command", "").strip()
    schedule = normalize_schedule(data.get("schedule"))

    if not name or not command:
        return jsonify({"error": "名称和命令不能为空"}), 400

    tasks = load_json(TASKS_FILE)
    task = next((t for t in tasks if t["id"] == task_id), None)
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
    task = next((t for t in tasks if t["id"] == task_id), None)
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
    logs = load_json(LOGS_FILE)
    if month:
        logs = [l for l in logs if l["date"].startswith(month)]
    return jsonify(logs)


@app.route("/api/status/<task_id>", methods=["GET"])
def get_task_status(task_id):
    with running_lock:
        task_info = running_tasks.get(task_id)
        is_running = task_info is not None
        log_id = task_info["log_id"] if task_info else None
    latest_log = None
    if log_id:
        logs = load_json(LOGS_FILE)
        latest_log = next((l for l in logs if l["id"] == log_id), None)
    return jsonify({"running": is_running, "log": latest_log})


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
