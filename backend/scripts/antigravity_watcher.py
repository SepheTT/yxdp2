#!/usr/bin/env python3
"""Antigravity activity watcher — sends macOS notification when AI is likely waiting for user input.

Logic:
  1. Watch ~/.gemini/antigravity/brain/ for file changes (FSEvents via watchdog)
  2. When files are being written rapidly → AI is working
  3. When writes stop for IDLE_THRESHOLD seconds after a burst → AI is probably waiting
  4. Send a macOS desktop notification with sound

Usage:
    pip install watchdog   # one-time
    python3 scripts/antigravity_watcher.py          # foreground
    python3 scripts/antigravity_watcher.py --daemon  # background (nohup)

Stop:
    kill $(cat /tmp/antigravity_watcher.pid)
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import threading
from pathlib import Path

# --- Config ---
WATCH_DIR = Path.home() / ".gemini" / "antigravity" / "brain"
IDLE_THRESHOLD = 30        # seconds of silence after activity = "waiting"
MIN_BURST_EVENTS = 3       # minimum file events to count as "AI was working"
COOLDOWN = 120             # don't re-notify within this many seconds
PID_FILE = "/tmp/antigravity_watcher.pid"


def mac_notify(title: str, message: str) -> None:
    """Send a macOS desktop notification with sound."""
    try:
        subprocess.run([
            "osascript", "-e",
            f'display notification "{message}" with title "{title}" sound name "Ping"'
        ], timeout=5, check=False, capture_output=True)
    except Exception:
        pass


class ActivityMonitor:
    def __init__(self):
        self.lock = threading.Lock()
        self.event_count = 0
        self.last_event_time = 0.0
        self.last_notify_time = 0.0
        self.was_active = False

    def on_file_change(self):
        with self.lock:
            self.event_count += 1
            self.last_event_time = time.time()
            if not self.was_active and self.event_count >= MIN_BURST_EVENTS:
                self.was_active = True
                print(f"  [🔵] AI 开始工作 (已检测到 {self.event_count} 个文件变更)")

    def check_idle(self):
        with self.lock:
            now = time.time()
            elapsed = now - self.last_event_time if self.last_event_time > 0 else 0

            if (self.was_active
                    and elapsed >= IDLE_THRESHOLD
                    and (now - self.last_notify_time) >= COOLDOWN):
                self.was_active = False
                self.event_count = 0
                self.last_notify_time = now
                return True  # should notify
        return False


def run_with_watchdog(monitor: ActivityMonitor):
    """Use watchdog library for efficient FS monitoring."""
    from watchdog.observers import Observer
    from watchdog.events import FileSystemEventHandler

    class Handler(FileSystemEventHandler):
        def on_any_event(self, event):
            # Ignore directory events and .DS_Store
            if event.is_directory:
                return
            path = event.src_path
            if ".DS_Store" in path:
                return
            monitor.on_file_change()

    observer = Observer()
    observer.schedule(Handler(), str(WATCH_DIR), recursive=True)
    observer.start()
    print(f"  [watchdog] 监听目录: {WATCH_DIR}")
    return observer


def run_with_polling(monitor: ActivityMonitor):
    """Fallback: poll directory mtime every 2 seconds."""
    print(f"  [polling] 监听目录: {WATCH_DIR} (每2秒检查)")

    last_snapshot: dict[str, float] = {}

    def poll():
        nonlocal last_snapshot
        while True:
            try:
                current: dict[str, float] = {}
                for p in WATCH_DIR.rglob("*"):
                    if p.is_file() and ".DS_Store" not in str(p):
                        try:
                            current[str(p)] = p.stat().st_mtime
                        except OSError:
                            pass

                # Check for new or modified files
                for path, mtime in current.items():
                    old_mtime = last_snapshot.get(path)
                    if old_mtime is None or mtime > old_mtime:
                        monitor.on_file_change()

                last_snapshot = current
            except Exception:
                pass
            time.sleep(2)

    t = threading.Thread(target=poll, daemon=True)
    t.start()


def main():
    parser = argparse.ArgumentParser(description="Antigravity activity watcher")
    parser.add_argument("--daemon", action="store_true", help="Run in background")
    args = parser.parse_args()

    if not WATCH_DIR.exists():
        print(f"⚠️  目录不存在: {WATCH_DIR}")
        print("  请先使用 Antigravity 发起一次对话后再启动监控。")
        sys.exit(1)

    if args.daemon:
        # Fork to background
        pid = os.fork()
        if pid > 0:
            print(f"🚀 后台运行中 (PID: {pid})")
            print(f"   停止: kill $(cat {PID_FILE})")
            with open(PID_FILE, "w") as f:
                f.write(str(pid))
            sys.exit(0)
        # Child process continues
        os.setsid()

    print("=" * 50)
    print("🔭 Antigravity Activity Watcher")
    print(f"   空闲阈值: {IDLE_THRESHOLD}s | 冷却: {COOLDOWN}s")
    print("=" * 50)

    monitor = ActivityMonitor()

    # Try watchdog first, fall back to polling
    observer = None
    try:
        observer = run_with_watchdog(monitor)
    except ImportError:
        print("  ⚠️  watchdog 未安装，使用轮询模式 (pip install watchdog 可提升性能)")
        run_with_polling(monitor)

    # Write PID
    with open(PID_FILE, "w") as f:
        f.write(str(os.getpid()))

    print(f"\n✅ 监控已启动。当 AI 停止活动 {IDLE_THRESHOLD}s 后将发送桌面通知。")
    print("   按 Ctrl+C 停止\n")

    try:
        while True:
            time.sleep(5)
            if monitor.check_idle():
                print(f"  [🔔] 发送通知 — AI 已停止活动 {IDLE_THRESHOLD}s，可能在等你回复")
                mac_notify(
                    "🤖 Antigravity 等你回复",
                    "AI 已停止工作，可能需要你的输入或决策。"
                )
    except KeyboardInterrupt:
        print("\n👋 已停止监控")
        if observer:
            observer.stop()
            observer.join()
    finally:
        try:
            os.remove(PID_FILE)
        except OSError:
            pass


if __name__ == "__main__":
    main()
