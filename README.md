# TaskOrbit

TaskOrbit 是一个运行在本机的任务面板，用来管理和定时执行日常脚本、可执行程序或自定义命令。它默认只监听 `127.0.0.1`，任务配置和运行日志都保存在本地，适合 Windows 桌面环境长期运行。

## 功能特性

- 在本地网页面板中运行 Python 脚本、可执行程序或自定义 shell 命令。
- 支持按每天或每周的指定时间自动执行任务。
- 可选在当天首次启动时补跑漏掉的计划任务。
- 显示下次运行时间、实时输出、最近状态和日历式运行历史。
- 程序重启后会把遗留的 `running` 日志标记为已中断。
- 提供当天任务完成概览，并支持一键运行所有未完成日常。
- 可在设置面板里配置开机自启动、启动补跑、Bark 推送和 Windows 通知。

## 运行环境

- Windows 10/11
- Python 3.10 或更新版本
- `pip`

## 安装和启动

```powershell
git clone https://github.com/your-name/taskorbit.git
cd taskorbit
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

启动后如果浏览器没有自动打开，可以手动访问 <http://localhost:5000>。

也可以直接运行 `start.bat`。它会在 `requirements.txt` 发生变化时自动安装依赖，并在后台启动 TaskOrbit。

## 配置文件

TaskOrbit 会在 `data/` 目录下创建本地运行文件：

- `data/tasks.json`：你的任务定义
- `data/settings.json`：通知和启动设置
- `data/logs.json`：任务运行历史和命令输出
- `data/startup.log`：启动和依赖安装日志

这些文件默认不会进入 git，因为它们可能包含本机路径、账号昵称、命令输出、通知地址或其他个人数据。

仓库中只保留示例文件：

- `data/tasks.example.json`
- `data/settings.example.json`

如果需要手动准备配置，可以参考示例文件的结构，但不要把自己的真实 `data/tasks.json` 或 `data/settings.json` 提交到仓库。

## 开机自启动

推荐在 TaskOrbit 的设置面板中开启“开机自启动”，它会把启动入口添加到当前用户的 Windows 启动文件夹。

也可以使用旧版脚本手动管理：

```powershell
.\install_autostart.bat
.\uninstall_autostart.bat
```

## 安全说明

TaskOrbit 会执行你自己配置的命令。只添加你信任的命令，不要运行来源不明的脚本或程序。

默认情况下应用只绑定到 `127.0.0.1`。除非你完全理解风险，否则不要把它暴露到局域网或公网，因为这相当于把“执行本机命令”的能力开放出去。

发布自己的 fork 前，建议检查是否误暂存了个人文件：

```powershell
git status --short
git ls-files data
```

正常情况下，`data/` 目录里只有 `*.example.json` 应该被 git 跟踪。

## English Summary

TaskOrbit is a Windows-oriented local dashboard for running and scheduling recurring tasks. It stores task definitions, settings, and logs locally under `data/`, and these personal runtime files are ignored by git. See `data/tasks.example.json` and `data/settings.example.json` for example configuration.

## 许可证

MIT
