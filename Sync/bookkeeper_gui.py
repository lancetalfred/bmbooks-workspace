"""
BookKeeper — BMBooks Sync Monitor
Polls bookscan_sync.log every 2s and surfaces status, progress, and per-item
drill-down to Louisa without her needing to open a terminal.
"""

import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

try:                                   # tray icon is optional: without these, BookKeeper works as a plain window
    import pystray
    from PIL import Image, ImageDraw
except ImportError:
    pystray = None

# ── Paths (all relative to this script's directory) ──────────────────────────
BASE_DIR     = os.path.dirname(os.path.abspath(__file__))
SYNC_SCRIPT  = os.path.join(BASE_DIR, "bookscan_sync.py")
LOG_FILE     = os.path.join(BASE_DIR, "bookscan_sync.log")
LOCK_FILE    = os.path.join(BASE_DIR, "sync.lock")
SUMMARY_FILE = os.path.join(BASE_DIR, "last_run_summary.json")
ICON_FILE    = os.path.join(BASE_DIR, "bookkeeper.ico")

# Only one BookKeeper runs at a time. A second launch (the desktop shortcut while
# the tray copy is running) asks the first to show its window, then exits.
# Test copy (e.g. Z:\BookKeeper_test): set BOOKKEEPER_TEST=1 in that cmd window. It then
# uses its own port, so it can run beside the real BookKeeper, and Sync Now only dry-runs.
TEST_MODE     = os.environ.get("BOOKKEEPER_TEST") == "1"
INSTANCE_PORT = 47614 if TEST_MODE else 47613   # localhost only

# ── Log parsing patterns ──────────────────────────────────────────────────────
# Each pattern is anchored to the start of the log message (after the
# "date time [LEVEL] " prefix), so a book title containing e.g. "Started:" or
# "Sync complete" can't be mistaken for a control line.
RE_CREATED  = re.compile(r"^Created\s+\[([^\]]+)\]\s+(.+)")
RE_UPDATED  = re.compile(r"^Updated\s+\[([^\]]+)\]\s+(.+)")
RE_ERROR    = re.compile(r"^Error\s+\[([^\]]+)\]\s+(.+?)\s+—\s+(.+)")
RE_PROGRESS = re.compile(r"^\s*Progress:\s+(\d+)/(\d+)")
RE_STARTED  = re.compile(r"^Started:\s+(.+)")
RE_MODE     = re.compile(r"^Mode:\s+(.+)")
RE_COMPLETE = re.compile(r"^Sync complete")
RE_DETAIL_C = re.compile(r"^DETAIL_C\s+\[([^\]]+)\]\s+(.+)")
RE_DETAIL_U = re.compile(r"^DETAIL_U\s+\[([^\]]+)\]\s+(.+)")
RE_WARN     = re.compile(r"^WARN\s+\[([^\]]+)\]\s+(.+?)\s+\|\|\|\s+(.+)")
RE_PREFIX   = re.compile(r"^\d{4}-\d{2}-\d{2} [\d:,]+ \[[A-Z]+\] ")


def log_message(line):
    """Strip the 'date time [LEVEL] ' prefix from a log line."""
    return RE_PREFIX.sub("", line, count=1)


# Books the sync hid because Bookscan says they're not for the web (issue #42).
# The sync logs them as WARN lines with this prefix; they're expected, not a
# problem, so the window counts them separately from warnings. Must match
# process_dropped() in bookscan_sync.py (checked by test_hide_dropped.py).
HIDDEN_PREFIX = "Hidden from website — "
HIDING_PAUSED = "Hiding paused"


def split_warning(item):
    """Sort a (isbn, title, issue) warning into ("hidden", row) or ("warning", row).

    Hidden rows drop the prefix, so the popup shows just the reason.
    """
    isbn, title, issue = item[0], item[1], item[2]
    if issue.startswith(HIDDEN_PREFIX):
        return "hidden", [isbn, title, issue[len(HIDDEN_PREFIX):]]
    return "warning", [isbn, title, issue]


# ── Health: one headline from the last run's summary, the lock and the clock ──
# The sync writes last_run_summary.json after every real run (ok or failed) and
# touches sync.lock while it works. See "RUN HEALTH" in bookscan_sync.py.

STALE_SYNC_SECONDS = 2 * 3600   # no finished sync for this long = not working (hourly task)
LOCK_STALE_SECONDS = 15 * 60    # must match bookscan_sync.py: no heartbeat for this long = run died

GOOD, ATTENTION, NOT_WORKING, SYNCING = "good", "attention", "not_working", "syncing"
STATE_STYLE = {                  # headline, colour
    GOOD:        ("All good",        "#2a7a2a"),
    ATTENTION:   ("Needs attention", "#cc6600"),
    NOT_WORKING: ("Not working",     "#b00020"),
    SYNCING:     ("Syncing…",        "#1a5fb4"),
}


def clock(ts):
    """Epoch seconds -> '2:05 pm' (portable: no %-I on Windows)."""
    return time.strftime("%I:%M %p", time.localtime(ts)).lstrip("0").lower()


def _n(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def notification_for(summary):
    """(title, message) for the pop-up after a finished run. Louisa uses the
    'successful' pop-up as her sign the sync is working, so a finished run always
    says so, with anything to look at added after."""
    if summary.get("status") == "failed":
        return "BookKeeper ✖", f"Sync failed — {summary.get('reason') or 'unknown problem'}. Contact Lance."
    to_fix, paused = 0, False
    for item in summary.get("warning_items") or []:
        kind, row = split_warning(item)
        if kind == "hidden":
            continue
        if row[1] == HIDING_PAUSED:
            paused = True
        else:
            to_fix += 1
    hidden = summary.get("hidden", 0) or 0
    errors = len(summary.get("error_items") or []) or (summary.get("errors", 0) or 0)
    extras = []
    if hidden:
        extras.append(f"{hidden} hidden")
    if to_fix:
        extras.append(f"{_n(to_fix, 'book')} to fix")
    if paused:
        extras.append("hiding paused")
    if errors:
        extras.append(f"{_n(errors, 'book')} failed")
    message = (f"Bookscan ↔ Shopify sync successful — "
               f"{summary.get('created', 0)} new, {summary.get('updated', 0)} updated")
    if extras:
        message += " · " + " · ".join(extras)
    title = "BookKeeper ⚠" if (errors or to_fix or paused) else "BookKeeper ✓"
    return title, message


def show_notification(title, message):
    """Windows pop-up. Silent no-op if winotify is missing or Windows refuses."""
    try:
        from winotify import Notification
        Notification(app_id="BookKeeper", title=title, msg=message,
                     icon=ICON_FILE if os.path.exists(ICON_FILE) else "").show()
    except Exception:
        pass


def finished_at(summary):
    """When the summarised run finished, as epoch seconds (None if unknown).
    Older summaries only have a local 'completed' string."""
    if summary.get("finished_utc"):
        return float(summary["finished_utc"])
    try:
        return time.mktime(time.strptime(summary.get("completed", ""), "%Y-%m-%d %H:%M"))
    except ValueError:
        return None


def derive_state(summary, lock_mtime, now):
    """Return (state, detail) for the headline. Pure, so it's tested without a screen.

    summary    -- dict from last_run_summary.json, or None if there isn't one
    lock_mtime -- modified time of sync.lock (the heartbeat), or None if no sync is running
    now        -- epoch seconds
    """
    if lock_mtime is not None:
        if now - lock_mtime < LOCK_STALE_SECONDS:
            return SYNCING, ""
        return NOT_WORKING, "Sync stopped partway"
    if not summary:
        return NOT_WORKING, "No sync recorded yet"
    if summary.get("status") == "failed":
        return NOT_WORKING, summary.get("reason") or "Last sync failed"
    done = finished_at(summary)
    if done is None or now - done > STALE_SYNC_SECONDS:
        return NOT_WORKING, f"No sync since {clock(done)}" if done else "No recent sync"
    errors = len(summary.get("error_items") or []) or summary.get("errors", 0)
    if errors:
        return NOT_WORKING, f"{errors} book{'s' if errors != 1 else ''} failed to sync"
    to_fix, paused = 0, False
    for item in summary.get("warning_items") or []:
        kind, row = split_warning(item)
        if kind == "hidden":
            continue
        if row[1] == HIDING_PAUSED:
            paused = True
        else:
            to_fix += 1
    if to_fix:
        return ATTENTION, f"{to_fix} book{'s' if to_fix != 1 else ''} to fix in Bookscan"
    if paused:
        return ATTENTION, "Hiding paused"
    return GOOD, ""


class ToolTip:
    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.tip_window = None
        widget.bind("<Enter>", self._show)
        widget.bind("<Leave>", self._hide)

    def _show(self, event=None):
        if self.tip_window:
            return
        x = self.widget.winfo_rootx() + 20
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.tip_window = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        tk.Label(tw, text=self.text, justify="left",
                 background="#ffffe0", relief="solid", borderwidth=1,
                 font=("Segoe UI", 8), wraplength=300, padx=6, pady=4).pack()

    def _hide(self, event=None):
        if self.tip_window:
            self.tip_window.destroy()
            self.tip_window = None


class BookKeeperApp:
    def __init__(self, root, commands=None, start_hidden=False):
        self.root = root
        self.root.title("BookKeeper — TEST COPY" if TEST_MODE else "BookKeeper")
        self.root.resizable(True, True)
        self.root.minsize(600, 420)
        try:                           # BookKeeper's own icon on the window, taskbar and Alt+Tab
            self.root.iconbitmap(default=ICON_FILE)
        except (tk.TclError, OSError):
            pass                       # icon missing or not supported: keep the default
        self.commands      = commands or queue.Queue()   # from the tray and second launches (other threads)
        self.summary       = None
        self._last_notified = None   # finished time of the last run announced; None until startup load
        self._summary_mtime = None
        self.state         = None
        self.tray          = None
        self._was_running  = False
        self._closing      = False

        # Session state
        self.created_items       = []
        self.updated_items       = []
        self.error_items         = []
        self.warning_items       = []
        self.hidden_items        = []
        self.progress_max        = 0
        self._log_pos            = 0

        self._build_ui()
        self._reload_summary_if_changed()
        self._last_notified = finished_at(self.summary) if self.summary else 0   # don't announce the old result
        self._seek_log_to_end()
        if pystray is not None:
            self.tray = Tray(self.commands)
            self.root.protocol("WM_DELETE_WINDOW", self.root.withdraw)   # close = back to the tray
            if start_hidden:
                self.root.withdraw()
        self._poll()

    # ── UI construction ───────────────────────────────────────────────────────

    def _build_ui(self):
        BG = "white"
        self.root.configure(bg=BG)
        pad = {"padx": 12, "pady": 6}

        # Status row
        status_frame = tk.Frame(self.root, bg=BG)
        status_frame.pack(fill="x", **pad)

        help_btn = tk.Button(status_frame, text=" ? ",
                             font=("Segoe UI", 9), fg="#444444",
                             bg="#eeeeee", relief="flat", cursor="hand2",
                             command=self._show_help)
        help_btn.pack(side="right", padx=(0, 4))

        self.status_dot = tk.Label(status_frame, text="●", fg="grey",
                                   font=("Segoe UI", 14), bg=BG)
        self.status_dot.pack(side="left")
        ToolTip(self.status_dot, "Shows whether a sync is running and if anything needs your attention")

        self.status_label = tk.Label(status_frame, text="Up to date",
                                     font=("Segoe UI", 11, "bold"), fg="black", bg=BG)
        self.status_label.pack(side="left", padx=(4, 16))
        ToolTip(self.status_label, "Shows whether a sync is running and if anything needs your attention")

        self.last_sync_label = tk.Label(status_frame, text="Last sync: —",
                                        font=("Segoe UI", 9), fg="#444444", bg=BG)
        self.last_sync_label.pack(side="left")

        # One line of detail under the headline (reason, what needs fixing)
        self.detail_label = tk.Label(self.root, text="",
                                     font=("Segoe UI", 10), fg="#444444", bg=BG)
        self.detail_label.pack(anchor="w", padx=12)

        # Progress bar
        self.progress_var = tk.IntVar()
        self.progress_bar = ttk.Progressbar(self.root, variable=self.progress_var,
                                            maximum=100)
        self.progress_bar.pack(fill="x", padx=12, pady=(4, 2))
        ToolTip(self.progress_bar, "How far through the current sync we are")

        self.progress_label = tk.Label(self.root, text="",
                                       font=("Segoe UI", 9), fg="#444444", bg=BG)
        self.progress_label.pack(anchor="w", padx=12)

        ttk.Separator(self.root, orient="horizontal").pack(fill="x", padx=12, pady=6)

        # Count buttons (clickable)
        counts_frame = tk.Frame(self.root, bg=BG)
        counts_frame.pack(fill="x", padx=12, pady=2)

        self.created_btn = tk.Button(counts_frame, text="Created: 0",
                                     font=("Segoe UI", 10, "bold"), fg="#2a7a2a",
                                     bg=BG, relief="flat", cursor="hand2",
                                     command=lambda: self._show_detail("Created", self.created_items, ["ISBN", "Title", "Details"]))
        self.created_btn.pack(side="left", padx=(0, 24))
        ToolTip(self.created_btn, "Books added to the website in the last sync — click to see the list")

        self.updated_btn = tk.Button(counts_frame, text="Updated: 0",
                                     font=("Segoe UI", 10, "bold"), fg="#1a4a8a",
                                     bg=BG, relief="flat", cursor="hand2",
                                     command=lambda: self._show_detail("Updated", self.updated_items, ["ISBN", "Title", "Changed"]))
        self.updated_btn.pack(side="left", padx=(0, 24))
        ToolTip(self.updated_btn, "Books whose price, stock or details changed in Bookscan and were updated on the website — click to see what changed")

        self.hidden_btn = tk.Button(counts_frame, text="Hidden: 0",
                                    font=("Segoe UI", 10, "bold"), fg="#555555",
                                    bg=BG, relief="flat", cursor="hand2",
                                    command=lambda: self._show_detail("Hidden", self.hidden_items, ["ISBN", "Title", "Reason"]))
        self.hidden_btn.pack(side="left", padx=(0, 24))
        ToolTip(self.hidden_btn, "Books taken off the website (set to Draft) because Bookscan marks them not for the web — click to see the reason for each")

        self.warnings_btn = tk.Button(counts_frame, text="Warnings: 0",
                                      font=("Segoe UI", 10, "bold"), fg="#cc6600",
                                      bg=BG, relief="flat", cursor="hand2",
                                      command=lambda: self._show_detail("Warnings", self.warning_items, ["ISBN", "Title", "Issues"]))
        self.warnings_btn.pack(side="left", padx=(0, 24))
        ToolTip(self.warnings_btn, "Books with something missing in Bookscan (e.g. no price), and 'Hiding paused' — click to see which")

        self.errors_btn = tk.Button(counts_frame, text="Errors: 0",
                                    font=("Segoe UI", 10, "bold"), fg="#8a1a1a",
                                    bg=BG, relief="flat", cursor="hand2",
                                    command=lambda: self._show_detail("Errors", self.error_items, ["ISBN", "Title", "Reason"]))
        self.errors_btn.pack(side="left")
        ToolTip(self.errors_btn, "Books that failed to sync — click to see which")

        tk.Label(counts_frame, text="  ← click to view detail",
                 font=("Segoe UI", 8), fg="#aaa", bg=BG).pack(side="left")


        ttk.Separator(self.root, orient="horizontal").pack(fill="x", padx=12, pady=6)

        # Activity log
        tk.Label(self.root, text="Activity log:", font=("Segoe UI", 9, "bold"),
                 fg="black", bg=BG).pack(anchor="w", padx=12)

        log_frame = tk.Frame(self.root, bg=BG)
        log_frame.pack(fill="both", expand=True, padx=12, pady=(2, 8))

        scrollbar = tk.Scrollbar(log_frame)
        scrollbar.pack(side="right", fill="y")

        self.log_text = tk.Text(log_frame, height=10, width=72,
                                font=("Consolas", 9), state="disabled",
                                bg="#f0f0f0", fg="black",
                                yscrollcommand=scrollbar.set, wrap="none")
        self.log_text.pack(side="left", fill="both", expand=True)
        scrollbar.config(command=self.log_text.yview)
        self.log_text.tag_config("error", foreground="#cc0000")
        self.log_text.tag_config("created", foreground="#2a7a2a")
        self.log_text.tag_config("updated", foreground="#1a4a8a")
        self.log_text.tag_config("detail", foreground="#999999")
        self.log_text.tag_config("warning", foreground="#cc6600")
        self.log_text.tag_config("hidden", foreground="#555555")

        # Sync Now button
        self.sync_btn = tk.Button(self.root, text="  Sync Now  ",
                                  font=("Segoe UI", 11, "bold"),
                                  bg="#1A0A2E", fg="white",
                                  relief="flat", cursor="hand2",
                                  padx=16, pady=6,
                                  command=self._sync_now)
        self.sync_btn.pack(pady=(0, 14))
        ToolTip(self.sync_btn, "Run a sync right now instead of waiting for the next scheduled sync")

    # ── Startup — pre-populate from last run summary ──────────────────────────

    def _reload_summary_if_changed(self):
        """Load last_run_summary.json when the sync rewrites it. It's the record of the
        last finished run (ok or failed); the counts and lists come from it."""
        try:
            mtime = os.path.getmtime(SUMMARY_FILE)
        except OSError:
            return
        if mtime == self._summary_mtime:
            return
        try:
            with open(SUMMARY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return                     # mid-swap or unreadable: try again next poll
        self.summary = data
        self._announce(data)
        if self._lock_mtime() is not None:
            return                     # a run is going: the log fills the lists live; reload when it ends
        self._summary_mtime = mtime
        self.created_items[:] = data.get("created_items", [])
        self.updated_items[:] = data.get("updated_items", [])
        self.error_items[:]   = data.get("error_items", [])
        self.warning_items.clear()
        self.hidden_items.clear()
        for item in data.get("warning_items", []):
            self._add_warning(item)
        self._refresh_counts()

    def _announce(self, summary):
        """Pop-up for a run that finished since the last one announced."""
        if self._last_notified is None:
            return                     # startup load: nothing new to announce
        done = finished_at(summary)
        if done and done != self._last_notified:
            self._last_notified = done
            show_notification(*notification_for(summary))

    @staticmethod
    def _lock_mtime():
        try:
            return os.path.getmtime(LOCK_FILE)
        except OSError:
            return None

    # ── Log polling ───────────────────────────────────────────────────────────

    def _seek_log_to_end(self):
        if os.path.exists(LOG_FILE):
            with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as f:
                f.seek(0, 2)
                self._log_pos = f.tell()

    def _poll(self):
        self._handle_commands()
        if self._closing:
            return
        self._read_new_lines()
        running = self._lock_mtime() is not None
        if self._was_running and not running:
            self._summary_mtime = None     # run ended (incl. dry/single-book runs): lists come from the summary again
        self._was_running = running
        self._reload_summary_if_changed()
        self._update_status_dot()
        self.root.after(2000, self._poll)

    def _handle_commands(self):
        """Run requests from the tray menu or a second launch on the Tk thread."""
        while True:
            try:
                cmd = self.commands.get_nowait()
            except queue.Empty:
                return
            if cmd == "show":
                self.root.deiconify()
                self.root.lift()
                self.root.focus_force()
            elif cmd == "sync":
                self._sync_now()
            elif cmd == "quit":
                self._closing = True
                if self.tray:
                    self.tray.stop()
                self.root.destroy()
                return

    def _read_new_lines(self):
        if not os.path.exists(LOG_FILE):
            return
        with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as f:
            f.seek(self._log_pos)
            new_lines = f.readlines()
            self._log_pos = f.tell()

        for raw in new_lines:
            line = raw.strip()
            if not line:
                continue
            self._parse_line(line)
            self._append_log(line)

    def _parse_line(self, line):
        line = log_message(line)   # patterns are anchored to the message start
        # New sync starting — reset session state
        if RE_STARTED.search(line):
            self.created_items.clear()
            self.updated_items.clear()
            self.error_items.clear()
            self.warning_items.clear()
            self.hidden_items.clear()
            self.progress_var.set(0)
            self.progress_label.config(text="")
            self._refresh_counts()
            return

        if RE_MODE.search(line):
            return                     # technical detail; not shown to Louisa

        if m := RE_PROGRESS.search(line):
            current, total = int(m.group(1)), int(m.group(2))
            self.progress_max = total
            pct = int(current / total * 100) if total else 0
            self.progress_var.set(pct)
            self.progress_label.config(text=f"{current:,} / {total:,} products")
            return

        if RE_COMPLETE.search(line):
            self.progress_var.set(100)
            self._refresh_counts()
            return

        if m := RE_CREATED.search(line):
            self.created_items.append([m.group(1), m.group(2), ""])
            self._refresh_counts()
            return

        if m := RE_UPDATED.search(line):
            self.updated_items.append([m.group(1), m.group(2), ""])
            self._refresh_counts()
            return

        if m := RE_ERROR.search(line):
            self.error_items.append((m.group(1), m.group(2), m.group(3)))
            self._refresh_counts()
            return

        if m := RE_WARN.search(line):
            self._add_warning((m.group(1), m.group(2), m.group(3)))
            self._refresh_counts()
            return

        if m := RE_DETAIL_C.search(line):
            isbn, detail = m.group(1), m.group(2)
            for item in reversed(self.created_items):
                if item[0] == isbn:
                    item[2] = detail
                    break
            return

        if m := RE_DETAIL_U.search(line):
            isbn, detail = m.group(1), m.group(2)
            for item in reversed(self.updated_items):
                if item[0] == isbn:
                    item[2] = detail
                    break
            return

    def _add_warning(self, item):
        kind, row = split_warning(item)
        (self.hidden_items if kind == "hidden" else self.warning_items).append(row)

    def _append_log(self, line):
        # DETAIL lines are parsed for the popup but not shown in the activity log
        if "DETAIL_C" in line or "DETAIL_U" in line:
            return

        tag = None
        if "Error" in line:
            tag = "error"
        elif HIDDEN_PREFIX in line:
            tag = "hidden"
        elif "WARN" in line:
            tag = "warning"
        elif "Created" in line:
            tag = "created"
        elif "Updated" in line:
            tag = "updated"

        self.log_text.config(state="normal")
        # Extract just the time portion (HH:MM:SS) from the timestamp prefix
        parts = line.split(" ", 2)
        display = f"{parts[1][:8]}  {parts[2]}" if len(parts) >= 3 else line
        self.log_text.insert("end", display + "\n", tag or "")
        self.log_text.see("end")
        self.log_text.config(state="disabled")

    # ── UI updates ────────────────────────────────────────────────────────────

    def _refresh_counts(self):
        self.created_btn.config(text=f"Created: {len(self.created_items)}")
        self.updated_btn.config(text=f"Updated: {len(self.updated_items)}")
        self.hidden_btn.config(text=f"Hidden: {len(self.hidden_items)}")
        self.warnings_btn.config(text=f"Warnings: {len(self.warning_items)}")
        self.errors_btn.config(text=f"Errors: {len(self.error_items)}")

    def _update_status_dot(self):
        now = time.time()
        state, detail = derive_state(self.summary, self._lock_mtime(), now)
        headline, colour = STATE_STYLE[state]
        self.status_dot.config(fg=colour)
        self.status_label.config(text=headline, fg=colour)
        self.detail_label.config(text=detail)
        self.sync_btn.config(state="disabled" if state == SYNCING else "normal")

        done = finished_at(self.summary) if self.summary else None
        last = f"Last sync {clock(done)}" if done else "Last sync —"
        if done and time.localtime(done)[:3] != time.localtime(now)[:3]:
            last = f"Last sync {time.strftime('%d %b', time.localtime(done))} {clock(done)}"
        self.last_sync_label.config(text=last)

        if self.tray and (state, detail, last) != self.state:
            self.tray.show(state, " · ".join(x for x in (f"BookKeeper: {headline}", detail, last) if x))
        self.state = (state, detail, last)

    # ── Help popup ────────────────────────────────────────────────────────────

    def _show_help(self):
        win = tk.Toplevel(self.root)
        win.title("BookKeeper — Help")
        win.resizable(False, False)
        win.configure(bg="white")

        content = (
            "What is BookKeeper?\n\n"
            "BookKeeper keeps your Shopify bookshop in sync with your Bookscan catalogue.\n"
            "It runs automatically every hour, checking for new or changed products and\n"
            "updating your website — so you don't have to do anything.\n\n"
            "─────────────────────────────────────\n"
            "Status dot colours\n"
            "─────────────────────────────────────\n"
            "●  Green   — All good: last sync worked, nothing to fix\n"
            "●  Orange  — Needs attention: books to fix in Bookscan\n"
            "●  Red     — Not working: the last sync failed or stopped partway,\n"
            "             books failed to sync, or no sync for 2 hours\n"
            "●  Blue    — Syncing right now\n\n"
            "The same dot shows in the tray, next to the clock.\n\n"
            "─────────────────────────────────────\n"
            "What the counts mean\n"
            "─────────────────────────────────────\n"
            "Created   — New books added to your Shopify store\n"
            "Updated   — Books whose details changed and were refreshed\n"
            "Hidden    — Books taken off the website because Bookscan\n"
            "            marks them not for the web (set to Draft, not deleted)\n"
            "Warnings  — Products with missing data (e.g. no price, no author)\n"
            "Errors    — Products that couldn't sync due to a technical problem\n\n"
            "Click any count to see the full list.\n\n"
            "─────────────────────────────────────\n"
            "What to do\n"
            "─────────────────────────────────────\n"
            "Hidden    — Nothing. To bring a book back, change it in Bookscan.\n"
            "Warnings  — Fix the issue in Bookscan. It will clear on the next sync.\n"
            "Errors    — Note which books are affected and contact Lance.\n"
            "Nothing   — No action needed. BookKeeper is running on schedule."
        )

        tk.Label(win, text=content, justify="left",
                 font=("Segoe UI", 9), fg="black", bg="white",
                 padx=20, pady=16).pack()

        tk.Button(win, text="  Close  ", command=win.destroy,
                  font=("Segoe UI", 9), bg="#1A0A2E", fg="white",
                  relief="flat", padx=8, pady=4).pack(pady=(0, 16))

        win.geometry("460x520")

    # ── Sync Now ──────────────────────────────────────────────────────────────

    def _sync_now(self):
        lock = self._lock_mtime()
        if lock is not None and time.time() - lock < LOCK_STALE_SECONDS:   # a stale lock is taken over by the sync
            messagebox.showinfo("Sync in progress",
                                "A sync is already running.\nPlease wait for it to finish.")
            return
        args = [sys.executable, SYNC_SCRIPT, "--once"] + (["--dry-run"] if TEST_MODE else [])
        subprocess.Popen(args,
                         creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)

    # ── Detail popup ──────────────────────────────────────────────────────────

    def _show_detail(self, title, items, columns):
        if not items:
            messagebox.showinfo(title, f"No {title.lower()} items in the current session.")
            return

        win = tk.Toplevel(self.root)
        win.title(f"{title} — {len(items)} items")
        win.resizable(True, True)

        frame = tk.Frame(win)
        frame.pack(fill="both", expand=True, padx=8, pady=8)

        vsb = tk.Scrollbar(frame, orient="vertical")
        hsb = tk.Scrollbar(frame, orient="horizontal")

        tree = ttk.Treeview(frame, columns=columns, show="headings",
                            yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        vsb.config(command=tree.yview)
        hsb.config(command=tree.xview)

        col_widths = {"ISBN": 130, "Title": 260, "Details": 400, "Changed": 360, "Issues": 300, "Reason": 300}
        for col in columns:
            tree.heading(col, text=col)
            tree.column(col, width=col_widths.get(col, 200), minwidth=80)

        def _refresh_tree():
            tree.delete(*tree.get_children())
            for row in items:
                tree.insert("", "end", values=row)
            if win.winfo_exists():
                win.after(2000, _refresh_tree)

        _refresh_tree()

        tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        frame.grid_rowconfigure(0, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        win.geometry(f"{sum(col_widths.get(c, 200) for c in columns) + 40}x400")


# ── Tray icon (next to the Windows clock) ────────────────────────────────────

def _dot_image(colour, size=64):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse((6, 6, size - 6, size - 6), fill=colour, outline="white", width=4)
    return img


class Tray:
    """Coloured dot in the system tray. Runs on its own thread; menu clicks are
    queued for the Tk thread, since Tk isn't thread-safe."""

    def __init__(self, commands):
        self._commands = commands
        menu = pystray.Menu(
            pystray.MenuItem("Open BookKeeper", lambda: commands.put("show"), default=True),
            pystray.MenuItem("Sync Now", lambda: commands.put("sync")),
            pystray.MenuItem("Quit", lambda: commands.put("quit")),
        )
        self._icon = pystray.Icon("BookKeeper", _dot_image("#999999"), "BookKeeper", menu)
        self._icon.run_detached()

    def show(self, state, tooltip):
        self._icon.icon = _dot_image(STATE_STYLE[state][1])
        self._icon.title = tooltip[:127]           # Windows tooltip limit

    def stop(self):
        self._icon.stop()


# ── Single instance ──────────────────────────────────────────────────────────

HELLO = b"bookkeeper"


def claim_single_instance(commands):
    """Return True if this is the only BookKeeper. Otherwise ask the running one
    to show its window and return False. If something other than BookKeeper is on
    the port, start anyway (without single-instance) rather than vanish."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32":
        server.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        server.bind(("127.0.0.1", INSTANCE_PORT))
    except OSError:
        server.close()
        try:
            with socket.create_connection(("127.0.0.1", INSTANCE_PORT), timeout=2) as s:
                s.sendall(b"show")
                if s.recv(16) == HELLO:
                    return False           # the running BookKeeper will show itself
        except OSError:
            pass
        return True                        # port held by something else: run anyway
    server.listen(4)

    def _serve():
        while True:
            try:
                conn, _ = server.accept()
                with conn:
                    conn.settimeout(2)
                    if conn.recv(16) == b"show":
                        conn.sendall(HELLO)
                        commands.put("show")
            except OSError:
                continue

    threading.Thread(target=_serve, daemon=True).start()
    return True


if __name__ == "__main__":
    # --tray: start in the tray with the window hidden (used by the Windows Startup shortcut)
    commands = queue.Queue()
    if not claim_single_instance(commands):
        sys.exit(0)
    root = tk.Tk()
    app = BookKeeperApp(root, commands=commands, start_hidden="--tray" in sys.argv)
    root.mainloop()
